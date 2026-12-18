"""双桌宠共用的本地互动驱动；视觉位移不改窗口坐标或物理状态。"""
import math
import random
import time

from PyQt6.QtCore import QObject, QPointF, Qt, QTimer
from PyQt6.QtGui import QCursor

from ui.pet_artwork import PetArtwork
from ui.pet_effects import COLORS, PetEffects

SNACKS = {
    'token': ('星光 Token', 2, ('#fef3c7', '#93c5fd', '#e0e7ff')),
    'matcha': ('抹茶小鱼干', 4, ('#6ee7b7', '#f5a6d8', '#fef3c7')),
    'espresso': ('星云特浓', 3, ('#67e8f9', '#a5b4fc', '#ffffff')),
    'marshmallow': ('反重力软糖', 3, ('#f9a8d4', '#ddd6fe', '#bae6fd')),
    'star_soda': ('星海气泡水', 4, ('#6ee7b7', '#93c5fd', '#f9a8d4', '#fde68a')),
    'idea_candy': ('AI 灵感糖果', 4, ('#fde68a', '#fff7d6', '#f9a8d4')),
}


class PetPlay(QObject):
    def __init__(self, owner, autostart=True):
        super().__init__(owner.theme)
        self.owner, self.pet, self.theme = owner, owner.pet, owner.theme
        self.artwork = PetArtwork(self.pet)
        self.autostart, self.closed = autostart, False
        self.now = time.monotonic()
        self.cursor = QPointF()
        self._motion_cursor = None
        self.trail, self.flights, self.notes, self.particles = [], [], [], []
        self.wand, self.total_catches, self.catch_step = False, 0, 0
        self._near_since, self._catch_after, self._last_move = None, 0., 0.
        self.catch_accum, self._last_dust, self._last_aura = 0., 0., 0.
        self._previous_now = None
        self.shockwaves = []
        self.egg_fx, self.egg_events = {}, []
        self._sx = self._sy = 1.
        self._svx = self._svy = self._tilt = self._tilt_v = 0.
        self._feedback_tilt, self._feedback_tilt_until = 0., 0.
        self._body_stamp = None
        self.pop_at = None
        self.buff_kind, self.buff_until = '', 0.
        self.music_active, self._music_note_at = False, -float('inf')
        self.landing_at, self._landed = None, False
        self.wand_window = PetEffects(self, cursor=True)
        self.effects_window = PetEffects(self)
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(lambda: self.advance(time.monotonic(), QPointF(QCursor.pos())))
        self._reset_pose()

    def body(self):
        perch = self.theme.perch_view
        local = perch.body_rect if perch.active else self.artwork.body_rect()
        return local.translated(self.pet.pos())

    def paint_background(self, painter):
        """原版失重轨道后半环先于角色绘制，前半环仍留在穿透前景窗。"""
        if self.closed or self.egg_fx.get('kind') != 'zerog':
            return
        painter.save()
        painter.translate(-self.pet.x(), -self.pet.y())
        self.effects_window._paint_egg(painter, self.body(), self.now, background=True)
        painter.restore()

    def _wake(self):
        if self.autostart and not self.closed:
            self.timer.start(16)

    def set_wand(self, enabled):
        self.wand = bool(enabled)
        self.pet.wand_mode = self.wand
        self._near_since, self.catch_accum = None, 0.
        self._motion_cursor = None
        if not self.wand:
            self.trail.clear()
            self.wand_window.hide()
            self._sx = self._sy = 1.
            self._svx = self._svy = self._tilt = self._tilt_v = 0.
            self.pop_at = None
            self._reset_pose()
        self._wake()

    def set_music(self, active):
        active = bool(active)
        if self.music_active != active:
            self.music_active = active
            self._wake()

    def land(self, now=None):
        self.landing_at = time.monotonic() if now is None else now
        self._landed = False
        self._wake()

    def feed(self, kind, on_hit, now=None):
        if self.closed:
            return False
        kind = kind if kind in COLORS else 'token'
        if len(self.flights) >= 8:
            # 快速连点仍执行原业务，但不堆积无限视觉任务。
            on_hit()
            return False
        self.flights.append({'kind': kind, 'start': time.monotonic() if now is None else now,
                             'side': .14 if random.random() < .5 else .86, 'hit': on_hit})
        self._wake()
        return True

    def flight_point(self, flight, now):
        t = max(0., min(1., (now - flight['start']) / .340))
        body = self.body()
        end = QPointF(body.center().x(), body.top() + body.height() * .54)
        start = QPointF(body.left() + body.width() * flight['side'], body.top() + body.height() * .16)
        return start * (1 - t) + end * t + QPointF(0, -math.sin(t * math.pi) * 58)

    def buff(self, kind, duration, now=None):
        self.buff_kind = kind
        self.buff_until = (time.monotonic() if now is None else now) + max(0., duration)
        if kind:
            self._note({'zoomie': '加速 12s', 'float': '失重 10s', 'star_soda': '星海祝福 12s',
                        'idea_candy': '灵感闪光 8s'}.get(kind, kind), self.buff_until - max(0., duration),
                       color='#67e8f9' if kind == 'zoomie' else '#f9a8d4')
        if hasattr(self.pet, 'apply_buff'):
            self.pet.apply_buff(kind, duration)
        self._wake()

    def _burst(self, colors, now, count=14, shape='star4', point=None):
        body = self.body()
        point = point or QPointF(body.center().x(), body.top() + body.height() * .48)
        for i in range(count):
            angle = i * math.tau / count + (random.random() - .5) * .55
            speed = .85 + random.random() * 2.2
            self.particles.append({'start': now, 'x': point.x(), 'y': point.y(),
                                   'vx': math.cos(angle) * speed,
                                   'vy': math.sin(angle) * speed - (1.2 if shape in ('heart', 'note') else .65),
                                   'r': 1.8 + random.random() * 2.8 if shape == 'bokeh' else 4.2 + random.random() * 3.5,
                                   'alpha': .96,
                                   'decay': .013 if shape == 'note' else .019 + random.random() * .013,
                                   'color': colors[i % len(colors)],
                                   'shape': shape, 'rot': random.random() * math.pi,
                                   'vrot': (random.random() - .5) * .1,
                                   'glyph': ('♪' if i % 2 == 0 else '♫') if shape == 'note' else ''})
        self.particles = self.particles[-192:]

    def _note(self, text, now, point=None, color='#fde68a'):
        body = self.body()
        point = point or QPointF(body.center().x(), body.top() + body.height() * .34)
        self.notes.append({'text': text, 'start': now, 'point': QPointF(point), 'color': color})
        self.notes = self.notes[-8:]

    def _impulse(self, dx, dy, vx, vy, now):
        self._sx = max(.68, min(1.40, self._sx + dx))
        self._sy = max(.65, min(1.38, self._sy + dy))
        self._svx = max(-8., min(8., self._svx + vx))
        self._svy = max(-8., min(8., self._svy + vy))
        self.pop_at = now

    def _feedback(self, **kwargs):
        callback = getattr(self.owner, 'hakimi_feedback', None)
        if callback:
            callback(**kwargs)

    def _business_blocked(self):
        # 中断后定时器仍可推进；每帧重查本地协调器，避免忙锁期间重开光点。
        local = getattr(self.owner, 'hakimi', None)
        return bool(local is not None and local.blocked())

    def _on_cat(self, point):
        """抓捕使用桌宠局部 alpha 命中，兼容不提供协调器的离屏场景。"""
        local = getattr(self.owner, 'hakimi', None)
        hit = getattr(local, '_on_cat', None)
        if hit is not None:
            return bool(hit(point.x() - self.pet.x(), point.y() - self.pet.y()))
        return self.body().contains(point.toPoint())

    def _catch(self, now, point):
        from hakimi_gestures import pick_action
        self.catch_accum = 0.
        self._catch_after = now + 1.4
        self.total_catches += 1
        self.catch_step = min(3, self.total_catches)
        self._impulse(.18, -.15, 1.45, -1.45, now)
        self._note(f'★ 抓到了 ({self.catch_step}/3) +2 ♥', now, point + QPointF(0, -16))
        self._burst(('#f9a8d4', '#fde68a', '#93c5fd', '#ffffff'), now, 18, point=point)
        self.shockwaves.append({'point': QPointF(point), 'start': now, 'max': 74., 'color': '#f8aee2'})
        if self.total_catches == 3:
            self._feedback(clip='work_success', text='三连扑击达成！本喵就是星海第一捕光猎手👑',
                           popup='👑 星海捕光王', popup_color='#fde68a', easter_egg='wand_master',
                           reward={'affinity': 2}, sound='konamiFanfare', egg_fx='crown', egg_duration_ms=6200)
        else:
            self._feedback(clip='click_happy', text=pick_action('wandCatch'),
                           reward={'affinity': 2}, sound=('palm', 'starChime'))

    def pounce(self, point, now=None):
        """原版星光棒左键扑击；返回是否消耗点击，不接管窗口拖动。"""
        if (self.closed or not self.wand or self._business_blocked()
                or getattr(self.pet, 'is_dragging', False) or self.theme._perch_motion_owned()):
            return False
        from hakimi_gestures import pick_action
        now = time.monotonic() if now is None else now
        body = self.body()
        point = QPointF(point)
        target = QPointF(body.center().x(), body.top() + body.height() * .52)
        distance = math.hypot(point.x() - target.x(), point.y() - target.y())
        if self._on_cat(point) and distance < max(88., body.height() * .40) and now > self._catch_after - .5:
            self._catch(now, point)
        else:
            self.shockwaves.append({'point': point, 'start': now, 'max': 48., 'color': '#badcff'})
            self._burst(('#fde68a', '#f9a8d4', '#93c5fd', '#ffffff'), now, 10, point=point)
            self._sx, self._sy, self.pop_at = 1.13, .89, now
            self._feedback(clip='move_step', text=pick_action('wandMiss'))
        self._wake()
        return True

    def receive_feedback(self, *, now=None, **values):
        """消费本地手势原参数；clip/台词/可选音效由控制器独立处理。"""
        if self.closed:
            return
        now = time.monotonic() if now is None else now
        body = self.body()
        point = QPointF(self.pet.x() + values['x'], self.pet.y() + values['y']) if 'x' in values and 'y' in values else QPointF(body.center())
        for original in values.get('particles', ()):
            item = dict(original)
            item.update(start=now, x=self.pet.x() + item['x'], y=self.pet.y() + item['y'])
            self.particles.append(item)
        self.particles = self.particles[-192:]
        burst = values.get('burst')
        if burst:
            self._burst(tuple(burst['colors']), now, burst.get('count', 10), burst.get('shape', 'bokeh'), point)
        if values.get('popup'):
            self._note(values['popup'], now, point + QPointF(0, values.get('popup_dy', 0)),
                       values.get('popup_color', '#fef3c7'))
        if values.get('jelly'):
            self._impulse(*values['jelly'], now)
        if 'tilt' in values or 'target_tilt' in values:
            self._feedback_tilt = values.get('tilt', values.get('target_tilt', 0.))
            self._feedback_tilt_until = now + .560
        self._tilt_v += values.get('tilt_velocity', 0)
        wave = values.get('shockwave')
        if wave:
            self.shockwaves.append({'point': point, 'start': now, 'max': wave['radius'], 'color': wave['color']})
        kind = values.get('egg_fx')
        if kind in ('musicbox', 'spotlight', 'zerog', 'tokentax', 'shield', 'radar', 'heterochromia', 'crown', 'dizzy'):
            self.egg_fx = {'kind': kind, 'start': now, 'until': now + values.get('egg_duration_ms', 5000) / 1000}
            self.egg_events.clear()
            self.shockwaves.append({'point': QPointF(body.center().x(), body.top() + body.height() * .50),
                                   'start': now, 'max': body.height() * .46, 'color': 'rgba(180,214,255,0.66)'})
            if kind == 'musicbox':
                self.egg_events = [{'at': now + i * .620, 'kind': 'notes', 'index': i} for i in range(6)]
            elif kind == 'tokentax':
                self._sx, self._sy, self.pop_at = 1.24, .78, now
                self._burst(('#fda4af', '#fde68a', '#f5a6d8'), now, 16,
                            point=QPointF(body.center().x(), body.top() + body.height() * .46))
                self.egg_events = [{'at': now + .260, 'kind': 'tax'}]
        self._wake()

    def _advance_egg(self, now):
        if not self.egg_fx:
            return
        if now >= self.egg_fx['until']:
            self.egg_fx.clear()
            self.egg_events.clear()
            return
        body = self.body()
        remaining = []
        for event in self.egg_events:
            if now < event['at']:
                remaining.append(event)
            elif event['kind'] == 'notes':
                self._burst(('#f9a8d4', '#fde68a', '#93c5fd'), event['at'], 3, 'note',
                            QPointF(body.left() + body.width() * (.40 + event['index'] % 3 * .1),
                                    body.top() + body.height() * .30))
            else:
                self._note('猫粮税 +1', event['at'],
                           QPointF(body.left() + body.width() * .58, body.top() + body.height() * .44))
        self.egg_events = remaining

    def _reset_pose(self):
        for key, value in (('play_scale_x', 1.), ('play_scale_y', 1.), ('play_offset_x', 0.),
                           ('play_offset_y', 0.), ('play_tilt', 0.)):
            setattr(self.pet, key, value)

    def _pose(self, now, near, blocked, dt):
        self._reset_pose()
        if blocked:
            return
        perched = self.theme.perch_view.active
        delta = self.cursor.x() - self.body().center().x()
        target_tilt = max(-15., min(15., delta * .11)) if near else 0.
        if not near and now < self._feedback_tilt_until:
            target_tilt = self._feedback_tilt
        if self.pop_at is not None and now - self.pop_at > 1.2:
            self._sx = self._sy = 1.
            self._svx = self._svy = 0.
            self.pop_at = None
        steps = max(1, math.ceil(dt / .0085))
        step = dt / steps
        for _ in range(steps):
            self._svx += (-220 * (self._sx - 1) - 13.4 * self._svx) * step
            self._svy += (-220 * (self._sy - 1) - 13.4 * self._svy) * step
            self._sx += self._svx * step
            self._sy += self._svy * step
            self._tilt_v += (-168 * (self._tilt - target_tilt) - 12.6 * self._tilt_v) * step
            self._tilt += self._tilt_v * step
        self.pet.play_scale_x = max(.68, min(1.40, self._sx))
        self.pet.play_scale_y = max(.65, min(1.38, self._sy))
        self.pet.play_tilt = max(-28., min(28., self._tilt))
        if self.music_active and not near:
            self.pet.play_tilt += math.sin(now * math.tau * 1.35) * (1.4 if perched else 3.)
        if self.landing_at is not None:
            fraction = max(0., min(1., (now - self.landing_at) / .22))
            if not perched:
                self.pet.play_offset_y -= 10 * (1 - fraction * fraction)
        if self.buff_kind == 'float' and not perched and not hasattr(self.pet, 'apply_buff'):
            fade = min(1., (self.buff_until - now) / 1.2)
            self.pet.play_offset_y = (math.sin(now * 2.8) * 7 - (24 + math.sin(now * 2.1) * 7)) * fade
        elif self.buff_kind == 'zoomie' and not perched:
            self.pet.play_offset_y = -abs(math.sin(now / .110)) * 5
        if self.egg_fx.get('kind') == 'zerog' and not perched:
            elapsed, duration = now - self.egg_fx['start'], self.egg_fx['until'] - self.egg_fx['start']
            envelope = max(0., min(1., elapsed / .85) * min(1., (duration - elapsed) / .9))
            self.pet.play_tilt += (180 + math.sin(elapsed * 2.2) * 8) * envelope
            self.pet.play_offset_y += (-12 + math.sin(elapsed * 3.1) * 6) * envelope
            self.pet.play_offset_y -= round((34 + math.sin(elapsed * 2.4) * 6) * envelope)
        elif self.egg_fx.get('kind') == 'dizzy':
            self.pet.play_tilt += math.sin((now - self.egg_fx['start']) * 10) * (3 if perched else 11)

    def cancel(self):
        """中断临时表现；保留全局捕获计数，不执行未命中的投喂回调。"""
        for items in (self.flights, self.notes, self.particles, self.trail, self.shockwaves):
            items.clear()
        self.egg_fx.clear()
        self.egg_events.clear()
        self.buff_kind, self.buff_until, self.pop_at = '', 0., None
        self.landing_at = None
        self._near_since, self.catch_accum = None, 0.
        self._motion_cursor = None
        self._sx = self._sy = 1.
        self._svx = self._svy = self._tilt = self._tilt_v = 0.
        self._feedback_tilt, self._feedback_tilt_until = 0., 0.
        if hasattr(self.pet, 'apply_buff'):
            self.pet.apply_buff('', 0.)
        self._reset_pose()
        self.wand_window.hide()
        self.effects_window.hide()
        if not self.wand:
            self.timer.stop()

    def advance(self, now, cursor):
        if self.closed:
            return
        dt = max(.001, min(.033, now - self._previous_now)) if self._previous_now is not None else .016
        self._previous_now = now
        self.now, self.cursor = now, QPointF(cursor)
        visible = self.pet.isVisible() and not bool(self.pet.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        blocked = bool(self._business_blocked() or getattr(self.pet, 'is_dragging', False)
                       or self.theme._perch_motion_owned())
        body = self.body()
        stamp = (body.x(), body.y(), body.width(), body.height(), self.theme.perch_view.active)
        changed = self._body_stamp is not None and stamp != self._body_stamp
        self._body_stamp = stamp
        if not visible or blocked or changed:
            self.cancel()
            self.timer.setInterval(150)
            return
        self._advance_egg(now)
        if self.landing_at is not None:
            elapsed = now - self.landing_at
            if elapsed >= .22 and not self._landed:
                self._landed = True
                self._impulse(.14, -.12, .9, -.9, now)
            if elapsed >= 1.4:
                self.landing_at = None
        if self.music_active and now - self._music_note_at >= 1.6:
            self._music_note_at = now
            self._burst(('#c4b5fd', '#93c5fd', '#f9a8d4'), now, 1, 'note',
                        QPointF(body.center().x(), body.top() + body.height() * .2))
        previous = self._motion_cursor
        moving = previous is not None and math.hypot(self.cursor.x() - previous.x(), self.cursor.y() - previous.y()) >= 1.2
        self._motion_cursor = QPointF(self.cursor)
        inside = self.wand and self._on_cat(self.cursor)
        near = self.wand and body.adjusted(-55, -55, 55, 55).contains(self.cursor.toPoint())
        if inside and moving:
            self._last_move = now
            self.trail.append((QPointF(cursor), now))
            if now - self._last_dust > .055:
                self._last_dust = now
                self._burst(('#fde68a', '#f9a8d4'), now, 1, point=self.cursor)
                dust = self.particles[-1]
                dust.update(vx=(random.random() - .5) * .6, vy=.25 + random.random() * .45,
                            r=2.2 + random.random() * 1.8, alpha=.85, decay=.028, vrot=.08)
        self.trail = [(point, stamp) for point, stamp in self.trail[-18:] if now - stamp < .96 / (.055 * 60)]
        if not near:
            self.trail.clear()
            self.catch_accum = 0.
        elif inside:
            target = QPointF(body.center().x(), body.top() + body.height() * .52)
            distance = math.hypot(self.cursor.x() - target.x(), self.cursor.y() - target.y())
            if moving and distance < max(54., body.height() * .24):
                self.catch_accum += 16
                if self.catch_accum >= 320 and now > self._catch_after:
                    self._catch(now, self.cursor)
            else:
                self.catch_accum = max(0., self.catch_accum - 12)
        else:
            self.catch_accum = max(0., self.catch_accum - 14)
        remaining = []
        for flight in self.flights:
            if now - flight['start'] >= .340:
                accepted = flight['hit']()
                if accepted is False:
                    continue
                self._impulse(.14, -.12, 1.1, -1.1, now)
                name, affection, colors = SNACKS[flight['kind']]
                self._burst(colors, now, shape='heart' if flight['kind'] == 'matcha' else 'star4')
                self._note(f'+{affection} ♥ {name}', now, color=COLORS[flight['kind']])
                self._note('+8 EXP', now, QPointF(body.center().x(), body.top() + body.height() * .34 - 18))
            else:
                if random.random() < .55:
                    self._burst((COLORS[flight['kind']],), now, 1, 'bokeh', self.flight_point(flight, now))
                    self.particles[-1].update(vx=(random.random() - .5) * .8, vy=.4, r=2., alpha=.85, decay=.04)
                remaining.append(flight)
        self.flights = remaining
        self.notes = [item for item in self.notes if now - item['start'] < 1 / (.014 * 60)]
        self.particles = [item for item in self.particles if now - item['start'] < item['alpha'] / (item['decay'] * 60)]
        self.shockwaves = [item for item in self.shockwaves if now - item['start'] < .78 / (.030 * 60)]
        if now >= self.buff_until:
            self.buff_kind = ''
        if self.buff_kind and now - self._last_aura > .280:
            self._last_aura = now
            zoom = self.buff_kind == 'zoomie'
            point = QPointF(body.left() + body.width() * (.4 + random.random() * .2),
                            body.top() + body.height() * (.4 + random.random() * .35 if zoom else .78))
            colors = {'zoomie': ('#67e8f9', '#a5b4fc'),
                      'star_soda': ('#6ee7b7', '#93c5fd', '#f9a8d4', '#fde68a'),
                      'idea_candy': ('#fde68a', '#fff7d6', '#f9a8d4')}.get(
                          self.buff_kind, ('#f9a8d4', '#ddd6fe', '#bae6fd'))
            self._burst(colors, now, 1, 'star4' if self.buff_kind in ('zoomie', 'idea_candy') else 'bokeh', point)
        self._pose(now, near, blocked, dt)
        features = getattr(self.theme.controller, 'features', None)
        if hasattr(self.pet, 'avatar_label') and features is not None:
            features._classic_overlay()
        self.pet.update()
        self.wand_window.sync(inside)
        self.effects_window.sync(bool(self.flights or self.notes or self.particles or self.buff_kind or self.shockwaves or self.egg_fx))
        active = bool(self.landing_at is not None or self.music_active or self.flights or self.notes or self.particles or self.buff_kind or self.shockwaves or self.egg_fx or self.egg_events or self.pop_at is not None)
        active |= now < self._feedback_tilt_until or abs(self._tilt) + abs(self._tilt_v) > .01
        self.timer.setInterval(16 if active or near or now - self._last_move < .4 else 100)
        if not self.wand and not active:
            self.timer.stop()
            self._tilt = self._tilt_v = 0.
            self._reset_pose()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        self.cancel()
        self.pet.wand_mode = False
        for window in (self.wand_window, self.effects_window):
            window.hide()
            window.close()
            window.deleteLater()
        self.flights.clear()
