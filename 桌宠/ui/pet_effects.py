"""有限尺寸的穿透特效窗：矢量星心、零食贴图、金色飘字，不接收鼠标。"""
import math
import re
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QWidget

from app_paths import ASSETS_DIR

COLORS = {'token': '#fde68a', 'matcha': '#6ee7b7', 'espresso': '#67e8f9', 'marshmallow': '#f9a8d4',
          'star_soda': '#a5b4fc', 'idea_candy': '#fde68a'}


def effect_color(value):
    """Qt QColor不识别CSS rgba字符串，保留原版颜色及透明度。"""
    if isinstance(value, str) and value.startswith('rgba('):
        parts = re.findall(r'[\d.]+', value)
        if len(parts) == 4:
            return QColor(int(parts[0]), int(parts[1]), int(parts[2]), round(float(parts[3]) * 255))
    return QColor(value)


def star_path(size):
    path = QPainterPath()
    for i in range(8):
        angle = i * math.pi / 4
        r = size if i % 2 == 0 else size * .28
        point = QPointF(math.cos(angle) * r, math.sin(angle) * r)
        path.moveTo(point) if i == 0 else path.lineTo(point)
    path.closeSubpath()
    return path


def heart_path(size):
    path = QPainterPath(QPointF(0, size * .35))
    path.cubicTo(-size, -size * .35, -size * .55, -size, 0, -size * .35)
    path.cubicTo(size * .55, -size, size, -size * .35, 0, size * .35)
    return path


def lightning_path(size):
    path = QPainterPath(QPointF(size * .15, -size))
    for x, y in ((-.65, .12), (-.05, .12), (-.2, 1), (.7, -.2), (.08, -.2)):
        path.lineTo(x * size, y * size)
    path.closeSubpath()
    return path


class PetEffects(QWidget):
    def __init__(self, play, cursor=False):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.WindowTransparentForInput)
        self.play, self.cursor = play, cursor
        for flag in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_ShowWithoutActivating,
                     Qt.WidgetAttribute.WA_TransparentForMouseEvents):
            self.setAttribute(flag)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.snacks = {kind: QSvgRenderer(str(Path(ASSETS_DIR) / 'interaction_snacks' / (kind + '.svg')))
                       for kind in COLORS} if not cursor else {}

    def sync(self, visible):
        if not visible:
            self.hide()
            return
        body = self.play.body()
        rect = (QRectF(self.play.cursor.x() - 64, self.play.cursor.y() - 64, 128, 128) if self.cursor
                else QRectF(body).adjusted(-120, -130, 120, 50))
        if self.cursor:
            for point, _stamp in self.play.trail:
                rect = rect.united(QRectF(point.x() - 8, point.y() - 8, 16, 16))
        self.setGeometry(rect.toAlignedRect())
        if not self.isVisible():
            self.show()
        self.update()

    def _glow(self, painter, center, radius, color):
        glow = QRadialGradient(center, radius)
        tint = QColor(color)
        tint.setAlpha(120)
        glow.setColorAt(0, tint)
        tint.setAlpha(0)
        glow.setColorAt(1, tint)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(center, radius, radius)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.translate(-self.x(), -self.y())
        now, play = self.play.now, self.play
        body = play.body()
        if self.cursor:
            for i in range(1, len(play.trail)):
                previous, _ = play.trail[i - 1]
                point, stamp = play.trail[i]
                t = i / len(play.trail)
                alpha = max(0., .96 - (now - stamp) * 60 * .055)
                color = QColor('#fde68a' if t > .65 else '#f8aee2')
                color.setAlphaF(alpha * (.72 if t > .65 else .68))
                p.setPen(QPen(color, 1.4 + t * 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(previous, point)
            tx, ty = play.cursor.x(), play.cursor.y()
            rod = QLinearGradient(play.cursor, play.cursor + QPointF(26, 30))
            rod.setColorAt(0, QColor(255, 245, 220, 235))
            rod.setColorAt(.55, QColor(186, 214, 255, 184))
            rod.setColorAt(1, QColor(186, 214, 255, 0))
            p.setPen(QPen(rod, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(play.cursor + QPointF(3, 3), play.cursor + QPointF(26, 30))
            aura = QRadialGradient(play.cursor, 20)
            aura.setColorAt(0, QColor(255, 250, 235, 217))
            aura.setColorAt(.42, QColor(248, 174, 226, 92))
            aura.setColorAt(1, QColor(147, 197, 253, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(aura)
            p.drawEllipse(play.cursor, 20, 20)
            if play.catch_accum > 18:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(253, 230, 138, 224), 2))
                ring = QPainterPath()
                ring.arcMoveTo(QRectF(tx - 13.5, ty - 13.5, 27, 27), 90)
                ring.arcTo(QRectF(tx - 13.5, ty - 13.5, 27, 27), 90, -360 * min(1, play.catch_accum / 320))
                p.drawPath(ring)
            self._glow(p, play.cursor, 14, '#93c5fd')
            p.save()
            p.translate(play.cursor)
            p.rotate(math.degrees(now * 6))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor('#ffffff'))
            p.drawPath(star_path(8.2 + math.sin(now * 12) * 1.1))
            p.restore()
            p.end()
            return
        self._paint_egg(p, body, now)
        if play.buff_kind:
            center = QPointF(body.center())
            self._glow(p, center, max(body.width(), body.height()) * .6,
                       '#9adfff' if play.buff_kind == 'zoomie' else '#d7b7ff')
            for i in range(5):
                angle = now * .8 + i * math.tau / 5
                p.save()
                p.translate(center + QPointF(math.cos(angle) * body.width() * .6,
                                            math.sin(angle) * body.height() * .48))
                p.setBrush(QColor('#fff3dc'))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawPath(star_path(3 + math.sin(now * 3 + i)))
                p.restore()
        for flight in play.flights:
            t = max(0, min(1, (now - flight['start']) / .340))
            p.save()
            point = play.flight_point(flight, now)
            self._glow(p, point, 12, COLORS[flight['kind']])
            p.translate(point)
            p.rotate(-25 + 90 * t)
            scale = 1 if t < .8 else max(.05, (1 - t) / .2)
            p.scale(scale, scale)
            self.snacks[flight['kind']].render(p, QRectF(-22, -22, 44, 44))
            p.restore()
            p.save()
            p.translate(point + QPointF(13, -10))
            p.rotate(math.degrees(t * 9))
            p.setBrush(QColor(COLORS[flight['kind']]))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPath(star_path(7.5))
            p.restore()
        for wave in play.shockwaves:
            frames = max(0, (now - wave['start']) * 60)
            radius = wave['max'] + 1.8 / .14 - (wave['max'] + 1.8 / .14 - 12) * .86 ** frames
            if radius < wave['max']:
                p.save()
                p.setOpacity(max(0, .78 - frames * .030))
                p.setPen(QPen(effect_color(wave['color']), 1.25))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(wave['point'], radius, radius)
                p.restore()
        for item in play.particles:
            frames = max(0, (now - item['start']) * 60)
            alpha = max(0, item['alpha'] - frames * item['decay'])
            gravity = -.025 if item.get('antiGrav') else -.008 if item['shape'] in ('heart', 'note') else .022
            p.save()
            p.setOpacity(alpha)
            point = QPointF(item['x'] + item['vx'] * (1 - .97 ** frames) / .03,
                            item['y'] + item['vy'] * frames + gravity * frames * (frames - 1) / 2)
            if item['shape'] == 'bokeh':
                self._glow(p, point, item['r'] * 2.2, item['color'])
                p.restore()
                continue
            if item['shape'] == 'note':
                font = QFont('Microsoft YaHei UI', -1, QFont.Weight.DemiBold)
                font.setPixelSize(round(item['r'] * 2.1))
                p.setFont(font)
                p.setPen(effect_color(item['color']))
                p.drawText(point, item.get('glyph') or '♪')
                p.restore()
                continue
            if item['shape'] == 'star4':
                self._glow(p, point, item['r'] + 6, item['color'])
            p.translate(point)
            p.rotate(math.degrees(item['rot'] + frames * item['vrot']))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(item['color']))
            shape = {'heart': heart_path, 'lightning': lightning_path}.get(item['shape'], star_path)
            p.drawPath(shape(item['r']))
            p.restore()
        font = QFont('Microsoft YaHei UI', -1, QFont.Weight.DemiBold)
        font.setPixelSize(12)
        for note in play.notes:
            frames = max(0, (now - note['start']) * 60)
            p.save()
            p.setOpacity(max(0, 1 - frames * .014))
            p.translate(note['point'] + QPointF(0, -.78 * (1 - .96 ** frames) / .04))
            path = QPainterPath()
            path.addText(QPointF(0, 0), font, note['text'])
            p.translate(-path.boundingRect().width() / 2, 0)
            p.setPen(QPen(QColor('#665036'), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            p.setBrush(QColor(note['color']))
            p.drawPath(path)
            p.restore()
        p.end()

    def _paint_egg(self, painter, body, now, *, background=False):
        """pet-window.html:2457-2677 对应的原版彩蛋几何与相位。"""
        effect = self.play.egg_fx
        if not effect or (background and effect['kind'] != 'zerog'):
            return
        elapsed = now - effect['start']
        fade = max(0., min(1., (effect['until'] - now) / .650, elapsed * 3))
        kind, width, height = effect['kind'], body.width(), body.height()
        painter.save()
        painter.setOpacity(fade)
        painter.translate(body.topLeft())
        if kind == 'zerog':
            for index in range(2):
                rotation = (1 if index == 0 else -1) * elapsed * .75 + index * .8
                rx, ry = width * (.23 + index * .045), height * (.12 + index * .03)
                painter.save()
                painter.translate(width / 2, height * .54)
                painter.rotate(math.degrees(rotation))
                pen = QPen(QColor(148, 198, 255, 143) if index == 0 else QColor(246, 174, 224, 128), 1.25)
                pen.setDashPattern([4 / 1.25, 5 / 1.25])
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                path = QPainterPath()
                ellipse = QRectF(-rx, -ry, rx * 2, ry * 2)
                start = 180 if background else 0
                path.arcMoveTo(ellipse, start)
                path.arcTo(ellipse, start, -180)
                painter.drawPath(path)
                angle = elapsed * (2.4 if index == 0 else -2.1)
                if (math.sin(angle) < 0) == background:
                    painter.translate(math.cos(angle) * rx, math.sin(angle) * ry)
                    painter.rotate(math.degrees(elapsed * 3))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor('#fde68a' if index == 0 else '#bae6fd'))
                    painter.drawPath(star_path(6))
                painter.restore()
        elif kind == 'dizzy':
            for index in range(4):
                angle = elapsed * 4.8 + index * math.pi / 2
                painter.save()
                painter.translate(width * .5 + math.cos(angle) * width * .14,
                                  height * .24 + math.sin(angle) * height * .045)
                painter.rotate(math.degrees(angle))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor('#fde68a' if index % 2 == 0 else '#f5a6d8'))
                painter.drawPath(star_path(5.5 + math.sin(angle) * 1.4))
                painter.restore()
        elif kind == 'radar':
            for index in range(3):
                progress = (elapsed * .9 + index * .33) % 1
                radius = 8 + progress * height * .34
                painter.setPen(QPen(QColor(103, 232, 249, round((1 - progress) * .72 * 255)), 1.4))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                path = QPainterPath()
                rect = QRectF(width * .5 - radius, height * .22 - radius, radius * 2, radius * 2)
                path.arcMoveTo(rect, -207)
                path.arcTo(rect, -207, -126)
                painter.drawPath(path)
        elif kind == 'heterochromia':
            pulse = .7 + .3 * math.sin(elapsed * 5)
            for x, color in ((.465, '#f9a8d4'), (.535, '#fde68a')):
                center = QPointF(width * x, height * .46)
                self._glow(painter, center, 14 + pulse * 4, color)
                tint = QColor(color)
                tint.setAlphaF(.75 * pulse)
                painter.setPen(QPen(tint, 1.6))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(center, 13 + pulse * 4, 13 + pulse * 4)
        elif kind == 'shield':
            pulse = .8 + .2 * math.sin(elapsed * 10)
            path = QPainterPath()
            for index in range(6):
                angle = index * math.pi / 3 - math.pi / 6
                point = QPointF(width * .5 + math.cos(angle) * height * .36,
                                height * .56 + math.sin(angle) * height * .36)
                path.moveTo(point) if index == 0 else path.lineTo(point)
            path.closeSubpath()
            painter.setBrush(QColor(251, 113, 133, 26))
            painter.setPen(QPen(QColor(251, 113, 133, round(.78 * pulse * 255)), 2))
            painter.drawPath(path)
        elif kind == 'crown':
            center = QPointF(width * .5, height * .17 + math.sin(elapsed * 4) * 3)
            self._glow(painter, center, 24, '#fbbf24')
            path = QPainterPath()
            for index, (x, y) in enumerate(((-18, 12), (-21, -4), (-8, 3), (0, -11), (8, 3), (21, -4), (18, 12))):
                point = center + QPointF(x, y)
                path.moveTo(point) if index == 0 else path.lineTo(point)
            path.closeSubpath()
            painter.setBrush(QColor('#fde68a'))
            painter.setPen(QPen(QColor('#fffbeb'), 1.2))
            painter.drawPath(path)
        elif kind == 'spotlight':
            for index in range(2):
                painter.save()
                angle = (-.35 if index == 0 else .35) + math.sin(elapsed * 4.5 + index * 2) * .25
                painter.translate(width * (.22 if index == 0 else .78), 0)
                painter.rotate(math.degrees(angle))
                gradient = QLinearGradient(0, 0, 0, height)
                gradient.setColorAt(0, QColor(147, 197, 253, 87) if index == 0 else QColor(249, 168, 212, 87))
                gradient.setColorAt(1, QColor(255, 255, 255, 0))
                painter.setBrush(gradient)
                painter.setPen(Qt.PenStyle.NoPen)
                path = QPainterPath(QPointF(-6, 0))
                for point in (QPointF(-42, height), QPointF(42, height), QPointF(6, 0)):
                    path.lineTo(point)
                path.closeSubpath()
                painter.drawPath(path)
                painter.restore()
        # musicbox/tokentax 原版没有持续shader，由620ms音符/260ms税收编排体现。
        painter.restore()
