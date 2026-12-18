"""零模型调用的陪伴规则；独立存储，与原配置白名单互不影响。"""
import copy
import json
import logging
import math
import random
import re
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PyQt6.QtCore import QEvent, QPoint, Qt, QTimer
from PyQt6.QtWidgets import QApplication

from atomic_json import write_json
from hakimi_economy import migrate_care, validate_economy

LOG = logging.getLogger(__name__)
DEFAULT_FAVORITES = ['happy', 'gemini:可爱宅舞', 'gemini:放烟花',
                     'gemini:星星精灵现世', 'gemini:用蓬松紫色猫尾拍打地面', 'gemini:猫耳娘屈膝礼仪']


class InteractionStore:
    def __init__(self, path):
        self.path = Path(path)
        self.error = ''
        self.data = self.defaults()
        try:
            if self.path.exists():
                if self.path.stat().st_size > 65536:
                    raise ValueError('互动配置过大')
                raw = json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(raw, dict):
                    raise ValueError('互动配置格式无效')
                self.data.update({k: v for k, v in raw.items() if k in self.data})
                self.data['local_care'] = migrate_care(self.data['local_care'])
                self.validate(self.data)
                self.data['local_care'] = {**self.defaults()['local_care'], **self.data['local_care']}
        except (OSError, ValueError, TypeError) as exc:
            self.error = str(exc)
            self.data = self.defaults()  # 损坏文件保留，启动不崩溃。

    @staticmethod
    def defaults():
        return {'milestone_enabled': True, 'music_enabled': True, 'context_enabled': True,
                'feed_combo_enabled': True, 'peek_enabled': False, 'codex_enabled': True, 'wheel_gesture': 'middle',
                'interaction_sound_enabled': None,
                'dynamic_ai_enabled': False, 'dynamic_ai_cooldown': 90, 'dynamic_ai_budget': 12,
                'dynamic_ai_date': '', 'dynamic_ai_used': 0,
                'local_care': migrate_care({'exp': 0, 'starCoins': 40, 'hunger': 82, 'energy': 88, 'mood': 86,
                               'pats': 0, 'feeds': 0, 'affinity': 0, 'dailyPats': 0, 'dailyFeeds': 0,
                               'dailySpecial': 0, 'dailyDate': '', 'unlockedEggs': []}),
                'favorite_actions': list(DEFAULT_FAVORITES), 'daily_success_combo': 0, 'last_date': ''}

    @staticmethod
    def validate(data):
        if type(data.get('dynamic_ai_enabled')) is not bool:
            raise ValueError('动态互动开关无效')
        for name, low, high in (('dynamic_ai_cooldown', 60, 3600), ('dynamic_ai_budget', 0, 100),
                                ('dynamic_ai_used', 0, 100)):
            if type(data.get(name)) is not int or not low <= data[name] <= high:
                raise ValueError('动态互动限额无效')
        if not isinstance(data.get('dynamic_ai_date'), str) or len(data['dynamic_ai_date']) > 10:
            raise ValueError('动态互动日期无效')
        if data.get('interaction_sound_enabled') is not None and type(data['interaction_sound_enabled']) is not bool:
            raise ValueError('互动音效开关必须为布尔值或跟随原偏好')
        care = data.get('local_care', {})
        if (not isinstance(care, dict) or any(type(v) is not int or not 0 <= v <= 1000000000
                for k, v in care.items() if k not in ('dailyDate', 'unlockedEggs', 'inventory',
                    'equippedAccessories', 'unlockedAccessories', 'equippedAcc', 'ownedAccs', 'equipped_accessory'))
                or not isinstance(care.get('dailyDate', ''), str)
                or len(care.get('dailyDate', '')) > 10
                or not isinstance(care.get('unlockedEggs', []), list)
                or len(care.get('unlockedEggs', [])) > 100
                or any(not isinstance(k, str) or len(k) > 100 for k in care.get('unlockedEggs', []))):
            raise ValueError('本地互动成长记录无效')
        validate_economy(care)
        for name in ('milestone_enabled', 'music_enabled', 'context_enabled', 'feed_combo_enabled', 'peek_enabled', 'codex_enabled'):
            if type(data[name]) is not bool:
                raise ValueError('互动开关必须为布尔值')
        if data['wheel_gesture'] not in ('middle', 'shift_left', 'disabled'):
            raise ValueError('轮盘手势无效')
        favorites = data['favorite_actions']
        if (not isinstance(favorites, list) or len(favorites) > 6
                or any(not isinstance(k, str) or len(k) > 150 for k in favorites)
                or len(set(favorites)) != len(favorites)):
            raise ValueError('最多收藏6个不同动作')
        if type(data['daily_success_combo']) is not int or not 0 <= data['daily_success_combo'] <= 1000000:
            raise ValueError('连击次数无效')
        if not isinstance(data['last_date'], str) or len(data['last_date']) > 10:
            raise ValueError('日期无效')

    def update(self, **values):
        if values.keys() - self.data.keys():
            raise ValueError('未知互动配置项')
        new = copy.deepcopy(self.data)
        new.update(values)
        self.validate(new)
        write_json(self.path, new)
        self.data = new
        self.error = ''


class InteractionCoordinator:
    def __init__(self, theme, clock=time.monotonic, today=None):
        self.theme, self.pet, self.clock = theme, theme.pet, clock
        self.today = today or (lambda: datetime.now(timezone(timedelta(hours=8))).date().isoformat())
        self.store = InteractionStore(theme.panel.store.path.parent / 'companion_interactions.json')
        self.errors = deque(maxlen=8)
        self.last_state, self.think_at = None, None
        self.ide_sources = {}
        self.last_milestone = -float('inf')
        self.owned_action = None
        self.read_until, self.last_text = 0, None
        self.media, self.media_seen = {}, -float('inf')
        self.music_paused_at, self.music_action = None, None
        self.music_next_at, self.song_feedback_at = 0, -float('inf')
        self.last_song = None
        self.music_text = None
        self.low_battery_notified = set()
        self.feeds = deque(maxlen=100)
        self.feed_count = 0
        self._feed_combo_pending = None
        self.peek = PeekBehavior(self)
        self._closed = False
        self.recent_interaction = ''
        self._publish_care()
        from hakimi_dynamic import DynamicRemarks
        self.dynamic = DynamicRemarks(self)

    def care_snapshot(self):
        """对话调用方可读取独立副本，不能反写养成记录。"""
        result = copy.deepcopy(self.store.data['local_care'])
        result['recent'] = self.recent_interaction
        return result

    def _publish_care(self):
        from hakimi_context import publish
        publish(self, self.store.data['local_care'], self.recent_interaction)

    def save(self, **values):
        try:
            self.store.update(**values)
            return True
        except (OSError, ValueError) as exc:
            LOG.warning('互动配置未保存：%s', exc)
            self.theme.panel.status_label.setText('互动配置未保存，请检查写入权限。')
            return False

    def reward_local(self, delta=None, egg=None):
        """原版互动奖励独立落盘，不依赖IDE后端，也不改既有云端互动统计。"""
        care = copy.deepcopy(self.store.data['local_care'])
        old_level = int(math.sqrt(care['exp'] / 15)) + 1
        if care['dailyDate'] != self.today():
            care.update(dailyDate=self.today(), dailyPats=0, dailyFeeds=0, dailySpecial=0)
        delta = dict(delta or {})
        if egg:
            from hakimi_gestures import load_dialogue
            metadata = load_dialogue()['EGGS'].get(egg, {})
            seen = egg in care['unlockedEggs']
            for key, amount in {'affinity': 2 if seen else metadata.get('bonus', 0),
                                'exp': 4 if seen else 18, 'coins': 3 if seen else 15,
                                'mood': 10, 'dailySpecial': 1}.items():
                delta[key] = delta.get(key, 0) + amount
        for key, value in delta.items():
            key = 'starCoins' if key == 'coins' else key
            if key in care and type(care[key]) is int and type(value) is int:
                floor = {'hunger': 15, 'energy': 10, 'mood': 20}.get(key, 0)
                ceiling = 100 if key in ('hunger', 'energy', 'mood') else 1000000000
                care[key] = max(floor, min(ceiling, care[key] + value))
        if egg and egg not in care['unlockedEggs']:
            care['unlockedEggs'].append(egg)
        saved = self.save(local_care=care)
        if saved:
            self.recent_interaction = '刚解锁了彩蛋' if egg else '刚吃了零食' if delta.get('feeds') else '刚被温柔摸头' if delta.get('pats') else self.recent_interaction
            self._publish_care()
            if egg or int(math.sqrt(care['exp'] / 15)) + 1 > old_level:
                self.dynamic.request('egg' if egg else 'level', '刚解锁新彩蛋啦！' if egg else '小七升级了，一起庆祝一下吧！')
        return saved

    def protected(self):
        pet, ctrl = self.pet, self.theme.controller
        dialog = getattr(pet, 'interaction_dialog', None)
        bubble = getattr(pet, 'bubble', None)
        label = getattr(bubble, 'label', None)
        text = label.text() if label is not None else None
        if text != self.last_text:
            self.last_text = text
            if text:
                self.read_until = self.clock() + 15
        return bool((dialog and dialog.isVisible()) or (bubble and bubble.isVisible())
                    or self.clock() < self.read_until
                    or time.monotonic() < getattr(getattr(ctrl, 'features', None), 'user_text_until', 0))

    def blocked(self, reading=True):
        pet, ctrl = self.pet, self.theme.controller
        actions = getattr(pet, 'action_config', {})
        smart = getattr(ctrl, 'smart', None)
        return bool(self.theme.closed or self.theme._busy() or not pet.isVisible()
                    or (smart is not None and smart.blocked())
                    or getattr(getattr(ctrl, 'screenshot_qa', None), 'busy', False)
                    or pet.windowFlags() & Qt.WindowType.WindowTransparentForInput
                    or getattr(pet, 'wand_mode', False)
                    or getattr(pet, 'random_actions_enabled', True) is False
                    or getattr(pet, '_loop_override', None) is True
                    or (isinstance(actions, dict) and actions.get('enabled') is False)
                    or getattr(self.theme.controls, '_stroll_active', False)
                    or QApplication.activePopupWidget() is not None
                    or (reading and self.protected()))

    def perform(self, candidates, text='', chars=None, manual=False):
        if self.peek.active or self.blocked(reading=not manual):
            return False
        catalog = getattr(self.pet, 'actions', {})
        catalog = catalog if isinstance(catalog, dict) else {}
        key = next((k for k in candidates if k in catalog), None)
        played = False
        if key and callable(getattr(self.pet, 'play_action', None)):
            played = bool(self.pet.play_action(key, loop=False))
            if played:
                self.owned_action = key
        elif not catalog and hasattr(self.pet, 'set_emotion'):
            self.pet.set_emotion('relieved')
            played = True
        if chars and hasattr(self.pet, 'spawn_particles'):
            self.pet.spawn_particles(10, chars=chars, colors=['#fde68a', '#f9a8d4', '#93c5fd'])
        if text and hasattr(self.pet, 'show_critique'):
            self.pet.show_critique(text)
            self.read_until = self.clock() + 15
        return played or bool(text)

    def reset_ide(self, source='Antigravity'):
        self.ide_sources.pop(source, None)
        if source == 'Antigravity':
            self.last_state, self.think_at = None, None
            self.errors.clear()

    def on_ide_state(self, state, source='Antigravity'):
        old, think_at, errors = self.ide_sources.get(source, (None, None, deque(maxlen=8)))
        if state == old:
            return False  # SSE重复广播不代表又完成一个任务。
        now = self.clock()
        self.ide_sources[source] = (state, now if state == 'think' else None, errors)
        if source == 'Antigravity':
            self.last_state, self.think_at, self.errors = state, now if state == 'think' else None, errors
        if old is None and state in ('error', 'success'):
            return False  # 断线重连的初始状态快照不计为新完成。
        if self.store.data['last_date'] != self.today():
            self.save(last_date=self.today(), daily_success_combo=0)
        cfg = self.store.data
        candidates, text, chars, cooldown = (), '', None, 120
        if state == 'error':
            self.save(daily_success_combo=0)
            errors.append(now)
            candidates = ('gemini:点击回应-害羞惊讶', 'gemini:用蓬松紫色猫尾拍打地面')
            text, chars = '报错也没关系，我陪你一点点排查喵。', ['♥', '✨']
            if len([t for t in errors if now - t <= 90]) >= 2:
                candidates = ('gemini:用蓬松紫色猫尾拍打地面', 'gemini:玩游戏气急败坏')
                text, chars, cooldown = '连踩两个报错啦，喝口水，我陪你慢慢排喵~', ['☕', '✨', '♥'], 180
        elif state == 'success':
            count = min(1000000, cfg['daily_success_combo'] + 1)
            self.save(daily_success_combo=count)
            errors.clear()
            if count % 3 == 0 or count % 5 == 0:
                candidates = ('gemini:放烟花', 'gemini:工作状态-雀跃庆祝')
                bonus = min(15, 5 + count // 3)
                if cfg['milestone_enabled']:
                    self.reward_local({'coins': bonus, 'dailySpecial': 1})
                text, chars = f'★ 协作连胜 x{count} +{bonus}币，撒花喵！', ['🎉', '✦', '⭐']
        elif old == 'think' and state in ('idle', 'result') and think_at is not None and now - think_at > 45:
            candidates = ('gemini:超大伸懒腰',)
        if (candidates and cfg['milestone_enabled'] and self.theme.cfg['work_actions']
                and now - self.last_milestone >= cooldown
                and self.perform(candidates, text, chars)):
            self.last_milestone = now
            play = getattr(self.theme.controls, 'play', None)
            if state == 'success' and play is not None:
                play.receive_feedback(popup=text.split('，')[0], popup_color='#fde68a',
                    burst={'count': 16, 'colors': ['#fde68a', '#fff7d6'], 'shape': 'star4'})
            self.dynamic.request('ide_error' if state == 'error' else 'ide_complete', text or '长时间任务结束，辛苦啦')
            return True
        return False  # 被阻挡的反馈不排队，不在用户读完后突然补播。

    def tick(self):
        self._publish_care()
        self.protected()
        self._tick_feed_combo()
        self.peek.tick()
        if self.peek.active:
            return
        self.tick_music()
        self.tick_peripheral()

    def tick_peripheral(self):
        """演出复用已读外设快照，不探测设备、不绕过原提醒设置。"""
        from peripheral_config import sample_max_age
        peripheral = getattr(self.theme.controller, 'peripherals', None)
        if peripheral is None or peripheral.closed or not peripheral.cfg.get('enabled'):
            return
        for device, sample in peripheral.snapshots.items():
            battery = sample.get('battery')
            fresh = 0 <= time.time() - sample.get('updated', 0) <= sample_max_age(device)
            if not sample.get('available') or not fresh:
                continue
            if sample.get('charging') or type(battery) is int and battery > 15:
                self.low_battery_notified.discard(device)
                continue
            if (type(battery) is not int or battery > 15 or device in self.low_battery_notified
                    or not peripheral.cfg.get('devices', {}).get(device)):
                continue
            # 不另加第二条提醒，原提醒规则负责文本；这里只追加单轮闪电。
            if not any(row.get('enabled') and row.get('device') == device for row in peripheral.cfg.get('rules', [])):
                continue
            if self.blocked():
                return
            play = getattr(self.theme.controls, 'play', None)
            if play is not None:
                play.receive_feedback(popup=f'⚡ {battery}%', popup_color='#fde68a',
                    burst={'count': 8, 'colors': ['#fde68a', '#fff7d6'], 'shape': 'lightning'})
                self.low_battery_notified.add(device)

    @staticmethod
    def weather_action_for(summary):
        if not isinstance(summary, str) or any(word in summary for word in ('查询失败', '暂不可用', '更新失败')):
            return ()
        # 只取每个城市首个实况温度，不把湿度、时刻、体感误当温度。
        match = re.search(r'(?<![\d.])(-?\d+(?:\.\d+)?)\s*℃', summary)
        temp = float(match[1]) if match else None
        if '雪' in summary or '冻' in summary or (temp is not None and temp <= 2):
            return ('gemini:堆雪人', 'gemini:涮火锅')
        if '雨' in summary or '雷' in summary:
            return ('gemini:嘟嘴吹泡泡特效',)
        if temp is not None and temp >= 30:
            return ('gemini:摇扇纳凉', 'gemini:吃冰淇淋融化')
        return ()

    @staticmethod
    def balance_action_for(status):
        if not isinstance(status, dict) or status.get('available') is not True:
            return ()
        remaining, ratio = status.get('total'), None
        quota = status.get('request_quota')
        if isinstance(quota, dict):
            row = next((row for row in quota.get('models', []) if isinstance(row, dict)
                        and row.get('model') == quota.get('selected_model')), None)
            if row is None:
                return ()  # 不拿其他模型或总账户额度代替当前模型。
            remaining = row.get('remaining')
            total = row.get('total')
            if (type(total) in (int, float) and math.isfinite(total) and total > 0
                    and type(remaining) in (int, float) and math.isfinite(remaining)):
                ratio = remaining / total
        if status.get('unlimited'):
            return ('gemini:余额-钱袋如常',)
        if type(remaining) not in (int, float) or not math.isfinite(remaining) or remaining < 0:
            return ()
        if remaining == 0:
            return ('gemini:余额-分文不剩',)
        if ratio is not None and ratio <= .2:
            return ('gemini:余额-数金皱眉',)
        if ratio is not None and ratio >= .6:
            return ('gemini:余额-钱袋满溢', 'gemini:余额-金袋叮当')
        return ('gemini:余额-钱袋如常',)  # 金额无额度上限时不臆测“充裕”。

    def on_feature_result(self, action, data):
        if action == 'media:refresh' and 'media' not in data.get('status', {}):
            try:
                media, _end = json.JSONDecoder().raw_decode(data.get('text', '').lstrip())
                if isinstance(media, dict):
                    self.on_media_snapshot({'media': media})
            except (ValueError, TypeError):
                pass
        if action.startswith('feed:') and any(e.get('source') == 'feeding' for e in data.get('events', [])):
            self.record_feed(action.split(':', 1)[1])
        if not self.store.data['context_enabled']:
            return
        candidates, chars = (), None
        if action == 'weather:current':
            candidates = self.weather_action_for(data.get('text', ''))
            chars = ['❄', '✨'] if any('雪' in k for k in candidates) else ['☀', '💧']
        elif action == 'balance:refresh':
            candidates = self.balance_action_for(data.get('status', {}).get('balance'))
            chars = ['✦', '✨']
        if candidates:
            self.perform(candidates, chars=chars, manual=True)  # 不改原查询文字及其保护时间。

    def record_feed(self, kind):
        now = self.clock()
        while self.feeds and now - self.feeds[0] > 300:
            self.feeds.popleft()
        self.feeds.append(now)
        self.feed_count = len(self.feeds)
        if self.feed_count < 3:
            return False
        self.feeds.clear()  # 三次组成一组，不让滑动窗口在第4次重复算第一个三连。
        if not self.store.data['feed_combo_enabled']:
            return False
        local = getattr(self.theme.controls, 'hakimi', None)
        if local is not None:
            # 三连奖励不能在道具飞行/吃零食时切换本体动作，否则上下文保护会清空它们。
            # 仅保留一次最新奖励；真实拖拽、模型请求等取消互动后不补播。
            self._feed_combo_pending = (local.epoch, now)
            return True
        return self._perform_feed_combo()

    def _tick_feed_combo(self):
        if self._feed_combo_pending is None:
            return
        epoch, stamp = self._feed_combo_pending
        local = getattr(self.theme.controls, 'hakimi', None)
        if (local is None or local.epoch != epoch or self.clock() - stamp > 15
                or not self.store.data['feed_combo_enabled'] or self.blocked(reading=False)):
            self._feed_combo_pending = None
            return
        if local.fx.active or self.theme.controls.play.flights:
            return
        self._feed_combo_pending = None
        self._perform_feed_combo()

    def _perform_feed_combo(self):
        candidates = ['gemini:偷吃零食被抓住', 'gemini:放烟花', 'gemini:扑克魔术']
        random.shuffle(candidates)
        triggered = self.perform(candidates, chars=['♥', '✦', '✨'], manual=True)
        if triggered and hasattr(self.pet, 'apply_buff'):
            self.pet.apply_buff('zoomie', 8.0)
        return triggered

    def on_media_snapshot(self, snapshot):
        if isinstance(snapshot.get('media'), dict):
            self.media = dict(snapshot['media'])
            self.media_seen = self.clock()
            self.media['lyric'] = snapshot.get('lyrics')

    def release_music(self):
        play = getattr(self.theme.controls, 'play', None)
        if play is not None:
            play.set_music(False)
        key, self.music_action = self.music_action, None
        # 只释放自己仍持有的动作，用户选择/思考/物理接管后绝不改回idle。
        if (key and getattr(self.pet, 'current_action_key', None) == key
                and not self.theme._busy() and hasattr(self.pet, 'set_action')):
            self.pet.set_action('idle')

    def tick_music(self):
        now = self.clock()
        label = getattr(getattr(self.pet, 'bubble', None), 'label', None)
        bubble = getattr(self.pet, 'bubble', None)
        own_caption = bool(label is not None and self.music_text and
                           getattr(bubble, '_full_text', label.text()) == self.music_text)
        if (not self.store.data['music_enabled'] or self.theme.state != 'idle'
                or getattr(self.theme, 'codex_state', 'idle') != 'idle'
                or self.blocked(reading=not own_caption) or now - self.media_seen > 12):
            self.release_music()
            return
        playing = self.media.get('available') is True and self.media.get('playing') is True
        play = getattr(self.theme.controls, 'play', None)
        if play is not None:
            play.set_music(playing)
        if not playing:
            if self.music_paused_at is None:
                self.music_paused_at = now
            if now - self.music_paused_at >= 6:
                self.release_music()
            return
        self.music_paused_at = None
        song = (str(self.media.get('title', '')), str(self.media.get('artist', '')))
        if song != self.last_song:
            self.last_song = song
            self.music_next_at = now
            if song[0] and now - self.song_feedback_at >= 15:
                lyric = self.media.get('lyric')
                line = lyric.get('text', '') if isinstance(lyric, dict) else ''
                text = ('🎵 ' + song[0] + (' · ' + song[1] if song[1] else '')
                        + ('\n' + line[:70] if line else ''))[:160]
                if self.perform((), text, ['♪', '♫', '✨'], manual=own_caption):
                    self.music_text = text
                    own_caption = True
                    self.song_feedback_at = now
        # 单次动作到期再选下一条，不用loop=True占住原有动作/物理状态。
        if now >= self.music_next_at:
            catalog = getattr(self.pet, 'actions', {})
            candidates = [k for k in ('gemini:悠闲哼歌', 'gemini:轻快摇摆舞',
                          'gemini:可爱宅舞', 'gemini:小提琴演奏')
                          if isinstance(catalog, dict) and k in catalog]
            if candidates:
                key = candidates[int(now // 20) % len(candidates)]
                if self.perform((key,), manual=own_caption):
                    self.music_action = key
                    self.music_next_at = now + 20

    def close(self):
        from hakimi_context import clear
        clear(self)
        self.dynamic.close()
        self._closed = True
        self._feed_combo_pending = None
        self.peek.close()
        self.release_music()
        self.reset_ide()


class PeekBehavior:
    """可取消的边缘探头，临时坐标不写入用户位置；点击与拖动分别处理。"""
    def __init__(self, coordinator):
        self.c = coordinator
        self.pet = coordinator.pet
        self.active = False
        self.last_interaction = coordinator.clock()
        self.origin = self.target = self.last_pos = None
        self.phase, self.phase_at = '', 0
        self.old_flip, self.old_action, self.action = False, None, None
        self.press = None
        self.replaying = False
        self.timer = QTimer(self.pet)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.tick)

    def eligible(self):
        theme = self.c.theme
        window = getattr(theme.controls, 'window', None)
        wheel = getattr(theme.controls, 'wheel', None)
        return bool(self.c.store.data['peek_enabled'] and not self.c.blocked()
                    and not (window and window.isVisible()) and not (wheel and wheel.isVisible())
                    and getattr(theme, 'desktop_pos', None) is None
                    and theme.state == 'idle' and getattr(theme, 'codex_state', 'idle') == 'idle')

    @staticmethod
    def edge_position(area, body, origin, left):
        # 以角色实际不透明轮廓计算45%露出，不能拿宽大的精灵留白当身体。
        x = (area.left() - body.right() + body.width() * .45 if left
             else area.right() + 1 - body.left() - body.width() * .45)
        y = max(area.top() - body.top(), min(origin.y(), area.bottom() + 1 - body.bottom()))
        return QPoint(round(x), round(y))

    def start(self):
        if not self.eligible() or self.c.clock() - self.last_interaction < 240:
            return False
        screen = self.pet.screen()
        if not screen:
            return False
        from pet_features.motion_bounds import BodyBounds
        self.origin = QPoint(self.pet.pos())
        self.old_flip = bool(getattr(self.pet, 'feature_flipped', False))
        self.old_action = getattr(self.pet, 'current_action_key', None)
        area = screen.availableGeometry()
        left = self.origin.x() + self.pet.width() // 2 < area.center().x()
        # feature_flipped与手动镜像异或，朝屏幕内侧。
        self.pet.feature_flipped = bool((not left) ^ bool(getattr(self.pet, 'manual_mirrored', False)))
        catalog = getattr(self.pet, 'actions', {})
        self.action = next((k for k in ('gemini:工作状态-原地踱步张望', 'gemini:点击回应-害羞惊讶')
                            if isinstance(catalog, dict) and k in catalog), None)
        if self.action and hasattr(self.pet, 'play_action'):
            self.pet.play_action(self.action, loop=False)
        body = BodyBounds().rect(self.pet)
        self.target = self.edge_position(area, body, self.origin, left)
        self.last_pos = QPoint(self.pet.pos())
        self.phase, self.phase_at = 'out', self.c.clock()
        self.active = True
        self.timer.start()
        return True

    def _move(self, point):
        self.last_pos = QPoint(point)
        self.pet.move(point)
        sync = getattr(self.c.theme, '_sync_bubble_pos', None)
        if callable(sync):
            sync()

    def cancel(self, restore=True):
        if not self.active:
            return
        self.active = False
        self.timer.stop()
        if restore:
            self.pet.feature_flipped = self.old_flip
        if restore and self.origin is not None:
            # 显示器被拔除后恢复到仍存在的可用区，不留在消失的屏幕上。
            screens = QApplication.screens()
            point = QPoint(self.origin)
            if screens and not any(s.availableGeometry().intersects(self.pet.rect().translated(point)) for s in screens):
                point = screens[0].availableGeometry().topLeft()
            self._move(point)
        if (self.action and getattr(self.pet, 'current_action_key', None) == self.action
                and not self.c.theme._busy() and hasattr(self.pet, 'set_action')):
            catalog = getattr(self.pet, 'actions', None)
            self.pet.set_action(self.old_action if isinstance(catalog, dict) and self.old_action in catalog else 'idle')
        self.last_interaction = self.c.clock()
        self.pet.update()

    def tick(self):
        if self.c._closed:
            return
        now = self.c.clock()
        if not self.active:
            self.start()
            return
        # 外部操作拥有位置时不拉回，避免把新的桌面工具目标覆盖掉。
        if self.pet.pos() != self.last_pos:
            self.cancel(restore=False)
            return
        if not self.eligible():
            self.cancel()
            return
        elapsed = now - self.phase_at
        if self.phase == 'hold':
            if elapsed >= 2.8 and self.press is None:
                self.phase, self.phase_at = 'back', now
            return
        fraction = min(1., max(0., elapsed / .45))
        eased = fraction * fraction * (3 - 2 * fraction)
        begin, end = (self.origin, self.target) if self.phase == 'out' else (self.target, self.origin)
        self._move(QPoint(round(begin.x() + (end.x() - begin.x()) * eased),
                          round(begin.y() + (end.y() - begin.y()) * eased)))
        if fraction == 1:
            if self.phase == 'out':
                self.phase, self.phase_at = 'hold', now
            else:
                self.cancel()

    def handle_event(self, event):
        if self.replaying:
            return False
        kind = event.type()
        if kind in (QEvent.Type.Enter, QEvent.Type.HoverEnter) and self.active and self.phase == 'hold':
            self.cancel()
            self.c.perform(('happy',), '被你发现啦！偷偷陪你一会儿喵 ✨', ['♥', '✨'], manual=True)
            self.c.reward_local({'dailySpecial': 1})
            return False
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            self.last_interaction = self.c.clock()
            if self.active and event.button() == Qt.MouseButton.LeftButton:
                self.press = event.globalPosition().toPoint()
                return True
            if self.active:
                self.cancel()
        elif kind == QEvent.Type.MouseMove and self.press is not None:
            if (event.globalPosition().toPoint() - self.press).manhattanLength() >= QApplication.startDragDistance():
                # 先复位，再把同一次按下交还原物理/拖拽；不改原运动配置。
                from PyQt6.QtCore import QPointF
                from PyQt6.QtGui import QMouseEvent
                point, self.press = self.press, None
                self.cancel()
                self.replaying = True
                try:
                    QApplication.sendEvent(self.pet, QMouseEvent(QEvent.Type.MouseButtonPress,
                        QPointF(self.pet.mapFromGlobal(point)), QPointF(point), Qt.MouseButton.LeftButton,
                        Qt.MouseButton.LeftButton, event.modifiers()))
                finally:
                    self.replaying = False
                return False
            return True
        elif kind == QEvent.Type.MouseButtonRelease:
            self.last_interaction = self.c.clock()
            if self.press is not None and event.button() == Qt.MouseButton.LeftButton:
                was_active = self.active
                self.press = None
                self.cancel()
                if not was_active:
                    return True
                if hasattr(self.pet, '_click_count'):
                    self.pet._click_count = 0
                self.c.perform(('happy',), '被你发现啦！偷偷看你在干嘛喵 👀', ['♥', '✨'], manual=True)
                return True
        elif kind == QEvent.Type.Hide and self.active:
            self.cancel()
        return False

    def close(self):
        self.press = None
        self.cancel()
        self.timer.stop()
