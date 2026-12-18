"""哈基米原版分区点击与顺毛检测，仅产生本地反馈，不占用模型业务锁。

原版依据（gemini-loop/pet-window.html，v10.70）：
6303-6322 六区命中；6340-6423 点击间隔、优先级、粒子与动作概率；
6771-6870 顺毛区域、步长、向下权重、165ms音符与14音符八音盒；
1283-1288、1333 相关彩蛋；3140-3145 音效映射；i18n.js:397 中文呼噜。
floating-pet.js:351-380 是透明命中/原生鼠标桥，不另设手势判定。

feedback(**kwargs) 接收 clip/text/duration_ms/popup/popup_color/x/y/sound、
sound_index、burst(count/colors/shape)、particles(原版数值字典)、tilt、jelly、
reward、easter_egg、egg_fx。坐标为 pet 的局部逻辑像素。
调用方负责动画覆盖/气泡/绘制/可选音效；本模块不播放、不联网、不写业务状态。
"""
import json
import math
import random
import sys
import time
from functools import lru_cache
from pathlib import Path

from PyQt6.QtCore import QEvent, QObject, QPointF, QRectF, Qt
from PyQt6.QtWidgets import QApplication


@lru_cache(maxsize=1)
def load_dialogue():
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
    return json.loads((base / 'assets/hakimi_fx/dialogue.zh-CN.json').read_text(encoding='utf-8'))


class DialogueBank:
    """沿用 dialogue-bank.js:21-36 的 Fisher-Yates 洗牌袋。"""
    def __init__(self, random_value=random.random):
        self.random_value = random_value
        self.bags = {}

    def pick(self, category, key):
        pools = load_dialogue()[category]
        fallback = 'body' if category == 'ZONES' else 'token' if category == 'SNACKS' else None
        lines = pools.get(key, pools.get(fallback, []))
        if not lines:
            return ''
        if len(lines) == 1:
            return lines[0]
        bag_key = category, key
        if not self.bags.get(bag_key):
            bag = list(lines)
            for i in range(len(bag) - 1, 0, -1):
                j = min(i, int(self.random_value() * (i + 1)))
                bag[i], bag[j] = bag[j], bag[i]
            self.bags[bag_key] = bag
        return self.bags[bag_key].pop()

    def pick_action(self, key):
        return self.pick('ACTIONS', key)

    def pick_zone(self, zone):
        return self.pick('ZONES', zone)

    def pick_snack(self, flavor):
        return self.pick('SNACKS', flavor)


_BANK = DialogueBank()
pick_action = _BANK.pick_action
pick_zone = _BANK.pick_zone
pick_snack = _BANK.pick_snack


def detect_hit_zone(cx, cy, width, height, facing_left=False):
    if not math.isfinite(cx) or not math.isfinite(cy):
        return 'head'
    nx, ny = cx / max(1, width), cy / max(1, height)
    if facing_left:
        nx = 1 - nx
    if .54 <= nx <= .65 and .29 <= ny <= .44:
        return 'hairpin'
    if .18 <= ny <= .29 and .44 <= nx <= .56:
        return 'ahoge'
    if .18 <= ny <= .38 and .36 <= nx <= .64:
        return 'head'
    if .38 < ny <= .54 and .40 <= nx <= .58:
        return 'face'
    if .53 <= nx <= .67 and .70 <= ny <= .96:
        return 'tail'
    return 'body'


class HakimiGestureController(QObject):
    def __init__(self, pet, feedback, *, blocked=None, on_cat=None, facing_left=None,
                 geometry=None, normalized_point=None, clock=time.monotonic,
                 random_value=random.random, hover_events=True):
        super().__init__(pet)
        self.pet, self.feedback, self.clock = pet, feedback, clock
        self.blocked = blocked or (lambda: False)
        self.on_cat = on_cat
        self.facing_left = facing_left or (lambda: bool(getattr(pet, 'feature_flipped', False))
                                          ^ bool(getattr(pet, 'manual_mirrored', False)))
        self.geometry = geometry or (lambda: pet.rect())
        # 返回已逆视觉镜像的原完整帧归一坐标；None 表示透明/剪裁区域。
        self.normalized_point = normalized_point
        self.random_value, self.dialogue = random_value, DialogueBank(random_value)
        self.hover_events = hover_events
        self.closed = False
        self.press_global = None
        self.press_moved = False
        self.poke_count, self.last_poke_at = 0, -float('inf')
        self.zone, self.zone_count, self.zone_at = '', 0, -float('inf')
        self.recent_zones, self.unlocked_eggs, self.egg_at = [], set(), {}
        self.stroke_last = None
        self.stroke_last_position = None
        self.stroke_outside_at = None
        self.stroke_last_at, self.stroke_dist, self.stroke_reward = 0, 0, 0
        self.stroke_sound_at, self.stroke_note = 0, 0
        self.stroke_popup = False
        self.stroke_bliss_until, self.rub_reward_at = 0, 0
        pet.setMouseTracking(True)
        pet.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        pet.installEventFilter(self)

    def close(self):
        if not self.closed:
            self.pet.removeEventFilter(self)
            self.closed = True
            self.reset()

    def reset_stroke(self):
        # 原版 resetStrokeTracker 不重置累计奖励、音符序号及音符冷却。
        self.stroke_last, self.stroke_dist, self.stroke_popup = None, 0, False
        self.stroke_last_position = None
        self.stroke_outside_at = None

    def reset(self):
        """模型请求、隐藏、停靠/角色切换等中断时丢弃尚未完成的手势。"""
        self.press_global, self.press_moved = None, False
        self.poke_count, self.zone_count = 0, 0
        self.recent_zones.clear()
        self.reset_stroke()
        self.stroke_reward, self.stroke_note, self.stroke_bliss_until = 0, 0, 0

    def _emit(self, **values):
        if not self.closed and not self.blocked():
            self.feedback(**values)

    def eventFilter(self, obj, event):
        if obj is not self.pet or self.closed:
            return False
        kind = event.type()
        if kind in (QEvent.Type.Hide, QEvent.Type.Close):
            self.reset()
            return False
        if kind == QEvent.Type.Leave:
            if self.stroke_outside_at is None:
                self.stroke_outside_at = self.clock() * 1000
            return False
        if kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick,
                        QEvent.Type.MouseMove, QEvent.Type.HoverMove, QEvent.Type.MouseButtonRelease):
            return False
        if self.blocked():
            self.reset()
            return False
        point = event.position()
        if kind == QEvent.Type.HoverMove:
            if self.hover_events and self.press_global is None:
                self.process_hover_move(point.x(), point.y())
            return False
        global_point = event.globalPosition()
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            self.reset_stroke()
            if event.button() == Qt.MouseButton.LeftButton:
                self.press_global, self.press_moved = QPointF(global_point), False
            else:
                self.press_global = None
        elif kind == QEvent.Type.MouseMove:
            if self.press_global is not None:
                self.press_moved |= ((global_point - self.press_global).manhattanLength()
                                     >= QApplication.startDragDistance())
                self.reset_stroke()
            elif (self.hover_events and event.buttons() == Qt.MouseButton.NoButton
                  and not getattr(self.pet, 'is_dragging', False)):
                self.process_hover_move(point.x(), point.y())
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            clicked = (self.press_global is not None and not self.press_moved
                       and (global_point - self.press_global).manhattanLength() < QApplication.startDragDistance())
            self.press_global = None
            if clicked:
                self.poke(point.x(), point.y())
            else:
                self.poke_count, self.zone_count = 0, 0
                self.recent_zones.clear()
        # 不接受、不吞任何鼠标事件，保留窗口拖拽。
        return False

    def _point(self, x, y):
        rect = QRectF(self.geometry())
        inside = rect.contains(QPointF(x, y)) and (self.on_cat is None or self.on_cat(x, y))
        if self.normalized_point is not None:
            normalized = self.normalized_point(x, y)
            if normalized is None:
                inside = False
            else:
                return (normalized[0] * max(1, rect.width()), normalized[1] * max(1, rect.height()),
                        max(1, rect.width()), max(1, rect.height()), inside, rect)
        return x - rect.x(), y - rect.y(), max(1, rect.width()), max(1, rect.height()), inside, rect

    def process_hover_move(self, x, y):
        """原版悬停微倾先响应，再按原顺毛阈值积累反馈。"""
        if (self.closed or self.blocked() or self.press_global is not None
                or getattr(self.pet, 'is_dragging', False)):
            self.reset_stroke()
            return
        _cx, _cy, _width, _height, inside, rect = self._point(x, y)
        if inside and self.clock() * 1000 >= self.stroke_bliss_until:
            norm = ((x - rect.x()) / max(1, rect.width()) - .5) * 2
            self._emit(target_tilt=max(-3.6, min(3.6, norm * 9.5)), x=x, y=y)
        self.process_hair_stroke(x, y)

    def trigger_egg(self, key, x, y):
        now = self.clock() * 1000
        if now - self.egg_at.get(key, -float('inf')) < 1200:
            return
        self.egg_at[key] = now
        egg = load_dialogue()['EGGS'][key]
        self.unlocked_eggs.add(key)
        self._emit(clip=egg['clip'], text=egg['line'], duration_ms=6500,
                   popup=egg['popup'], popup_color='#e0e7ff', x=x, y=y,
                   sound=egg.get('sfx') or egg.get('wav'), easter_egg=key,
                   egg_fx=egg['fxKind'], egg_duration_ms=egg['fxDur'],
                   jelly=(.11, -.10, .95, -.95))

    def poke(self, x, y):
        if self.closed or self.blocked():
            return
        cx, cy, width, height, inside, _rect = self._point(x, y)
        if not inside:
            return
        now = self.clock() * 1000
        zone = detect_hit_zone(cx, cy, width, height,
                               self.normalized_point is None and self.facing_left())
        self.poke_count = self.poke_count + 1 if now - self.last_poke_at < 2600 else 1
        self.last_poke_at = now
        self.zone_count = self.zone_count + 1 if zone == self.zone and now - self.zone_at < 2600 else 1
        self.zone, self.zone_at = zone, now
        self.recent_zones = [(z, at) for z, at in self.recent_zones if now - at < 5000]
        self.recent_zones.append((zone, now))
        egg_key = {'hairpin': (3, 'zerog'), 'ahoge': (3, 'ahoge_radar'),
                   'tail': (3, 'tail_alarm'), 'face': (4, 'heterochromia')}.get(zone)
        if egg_key and self.zone_count >= egg_key[0]:
            self.zone_count = 0
            self.trigger_egg(egg_key[1], x, y)
            return
        if self.poke_count >= 7:
            self.poke_count = 0
            self.trigger_egg('tokentax', x, y)
            return
        if len({z for z, at in self.recent_zones}) >= 3 and 'combo_fever' not in self.unlocked_eggs:
            self.recent_zones.clear()
            self.trigger_egg('combo_fever', x, y)
            return
        values = {'zone': zone, 'x': x, 'y': y, 'duration_ms': 3800,
                      'jelly': (.14, -.13, 1.15, -1.15), 'tilt_velocity': (cx / width - .5) * 116,
                      'reward': {'pats': 1, 'affinity': 1, 'exp': 4, 'coins': 2, 'mood': 5, 'energy': -1, 'dailyPats': 1}}
        if self.poke_count == 4:
            values.update(clip='click_tsundere', text=self.dialogue.pick_action('tsundere'), sound='hiss',
                          burst={'count': 10, 'colors': ['#fda4af', '#fde68a', '#f5a6d8'], 'shape': 'star4'})
        else:
            values['text'] = self.dialogue.pick_zone(zone)
            if zone == 'hairpin':
                values.update(clip='click_wave', sound='starChime', popup='✦ 星辉共鸣', popup_color='#fde68a',
                              shockwave={'radius': 54, 'color': 'rgba(250, 228, 174, 0.72)'},
                              burst={'count': 12, 'colors': ['#fde68a', '#93c5fd', '#ffffff'], 'shape': 'star4'})
            elif zone == 'ahoge':
                values.update(clip='turn', sound='radarPing',
                              burst={'count': 8, 'colors': ['#67e8f9', '#93c5fd', '#ffffff'], 'shape': 'star4'})
            elif zone == 'head':
                values.update(clip='click_happy' if self.random_value() < .65 else 'click_shy', sound='nya',
                              popup='+1 ♥', popup_color='#f9a8d4',
                              burst={'count': 8, 'colors': ['#f9a8d4', '#ddd6fe', '#fde68a'], 'shape': 'heart'})
            elif zone == 'face':
                values.update(clip='click_shy', sound='nya',
                              burst={'count': 8, 'colors': ['#f9a8d4', '#fda4af', '#fde68a'], 'shape': 'bokeh'})
            elif zone == 'tail':
                clip = 'click_tsundere' if self.random_value() < .55 else 'click_shy'
                values.update(clip=clip, sound='hiss' if clip == 'click_tsundere' else 'nya',
                              jelly=(-.13, .16, -1.25, 1.45),
                              burst={'count': 10, 'colors': ['#fda4af', '#c4b5fd', '#93c5fd'], 'shape': 'star4'})
            else:
                clip = 'click_tickle' if self.random_value() < .55 else 'click_happy'
                values.update(clip=clip, sound='bonk' if clip == 'click_tickle' else 'nya',
                              burst={'count': 9, 'colors': ['#93c5fd', '#ddd6fe', '#f5a6d8'], 'shape': 'star4'})
        self._emit(**values)

    def process_hair_stroke(self, x, y):
        if self.closed or self.blocked() or getattr(self.pet, 'is_dragging', False):
            self.reset_stroke()
            return
        cx, cy, width, height, inside, rect = self._point(x, y)
        now = self.clock() * 1000
        if self.stroke_outside_at is not None and now - self.stroke_outside_at > 240:
            self.reset_stroke()
        if not inside:
            # alpha 边缘/短暂 Leave 留出桥接时间，远离角色立即中断。
            far = (self.stroke_last_position is not None
                   and math.hypot(x - self.stroke_last_position[0],
                                  y - self.stroke_last_position[1]) > 64)
            if far or not rect.adjusted(-24, -24, 24, 24).contains(QPointF(x, y)):
                self.reset_stroke()
            elif self.stroke_outside_at is None:
                self.stroke_outside_at = now
            return
        self.stroke_outside_at = None
        nx, ny = cx / width, cy / height
        if self.normalized_point is None and self.facing_left():
            nx = 1 - nx
        upper = .19 <= ny <= .48 and .34 <= nx <= .66
        side = (.48 < ny <= .69 and .31 <= nx <= .69
                and (nx <= .45 or nx >= .55 or now < self.stroke_bliss_until))
        if not (upper or side):
            self.reset_stroke()
            return
        if self.stroke_last is None or now - self.stroke_last_at > 1200:
            self.stroke_last, self.stroke_last_at = (cx, cy), now
            self.stroke_last_position = (x, y)
            self.stroke_dist, self.stroke_popup = 0, False
            return
        dx, dy = cx - self.stroke_last[0], cy - self.stroke_last[1]
        step = math.hypot(dx, dy)
        if step < 2.2:
            return
        self.stroke_last, self.stroke_last_at = (cx, cy), now
        self.stroke_last_position = (x, y)
        if step > 64:
            return
        weighted = step * (1.28 if dy > .5 and abs(dy) >= abs(dx) * .6 else 1)
        self.stroke_dist += weighted
        self.stroke_reward += weighted
        if self.stroke_dist < 18:
            return
        self.stroke_bliss_until = now + 560
        tilt = max(-7.5, min(7.5, (cx / width - .5) * 14 + max(-5, min(5, dx * .35))))
        values = {'x': x, 'y': y, 'tilt': tilt}
        if now - self.stroke_sound_at >= 165 - 1e-6:
            self.stroke_sound_at = now
            self.stroke_note += 1
            cols = ['#f9a8d4', '#fde68a', '#bae6fd']
            parts = []
            for i in range(2):
                parts.append({'x': x + (self.random_value() - .5) * 8,
                    'y': y + (self.random_value() - .5) * 6,
                    'vx': dx * .08 + (self.random_value() - .5) * .65,
                    'vy': min(1.4, .28 + dy * .06) if dy > .5 else -(.45 + self.random_value() * .6),
                    'r': 4.4 if self.stroke_note >= 8 else 4, 'alpha': .95, 'decay': .017,
                    'color': cols[(self.stroke_note + i) % len(cols)],
                    'shape': 'note' if self.stroke_note >= 8 and i == 0 else 'heart' if i == 0 else 'star4',
                    'antiGrav': False, 'rot': self.random_value() * math.pi,
                    'vrot': (self.random_value() - .5) * .08, 'glyph': '♪'})
            values.update(particles=parts, jelly=(.055, -.048, .48, -.48))
            if self.stroke_note % 2 == 1:
                values.update(sound='purrNote', sound_index=self.stroke_note // 2)
            if not self.stroke_popup:
                self.stroke_popup = True
                values.update(popup='呼噜~ ✨', popup_color='#f9a8d4', popup_dy=-10)
        self._emit(**values)
        if self.stroke_reward >= 145 and now - self.rub_reward_at > 4200:
            self.rub_reward_at, self.stroke_reward, self.stroke_popup = now, 0, False
            self.stroke_bliss_until = now + 1350
            self._emit(text=self.dialogue.pick_action('rubPurr'), duration_ms=3200,
                       popup='顺毛呼噜 +1 ♥', popup_color='#f9a8d4', popup_dy=-12, x=x, y=y,
                       reward={'pats': 1, 'affinity': 1, 'exp': 6, 'coins': 3, 'mood': 8, 'dailyPats': 1})
        if self.stroke_note >= 14:
            self.stroke_note = 0
            self.trigger_egg('musicbox', x, y)
