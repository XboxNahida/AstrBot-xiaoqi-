"""1:1 复刻哈基米 6 款星光配饰（随小七呼吸、倾斜、翻转实时随身同步绘制）。"""
import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QLinearGradient, QPainterPath, QPen, QPolygonF

ACCESSORY_NAMES = {
    'none': '原初星姿',
    'halo': '星轨圣环',
    'glasses': '赛博星框',
    'crown': '星海小冠',
    'orbit': '双子卫星',
    'wings': '极光羽翼',
}


def accessory_layers(accessory):
    """兼容旧单选字符串；多槽按背饰、头饰、面饰的稳定顺序合成。"""
    if isinstance(accessory, dict):
        return tuple(accessory.get(slot, 'none') for slot in ('back', 'head', 'face'))
    return (accessory,)


def _draw_four_point_star(painter, cx, cy, r, rot_rad, fill_color, glow_color):
    painter.save()
    painter.translate(cx, cy)
    painter.rotate(math.degrees(rot_rad))
    # 柔和星芒外发光
    painter.setPen(Qt.PenStyle.NoPen)
    glow = QColor(glow_color)
    glow.setAlpha(95)
    painter.setBrush(QBrush(glow))
    painter.drawEllipse(QPointF(0, 0), r * 1.45, r * 1.45)

    # 四角星本体
    pts = []
    for i in range(8):
        angle = i * math.pi / 4.0
        rad = r if i % 2 == 0 else r * 0.36
        pts.append(QPointF(math.cos(angle) * rad, math.sin(angle) * rad))
    painter.setBrush(QBrush(QColor(fill_color)))
    painter.drawPolygon(QPolygonF(pts))
    painter.restore()


def draw_accessory_behind(painter, rect: QRectF, accessory: str, t: float):
    """在角色身体后方绘制配饰（极光羽翼）。"""
    if isinstance(accessory, dict):
        for item in accessory_layers(accessory):
            draw_accessory_behind(painter, rect, item, t)
        return
    if accessory != 'wings':
        return
    w, h = rect.width(), rect.height()
    x0, y0 = rect.left(), rect.top()
    flap = math.sin(t * 4.2) * 8.0  # 度

    painter.save()
    for side in (-1, 1):
        painter.save()
        painter.translate(x0 + w * (0.5 + side * 0.08), y0 + h * 0.56)
        painter.scale(side, 1.0)
        painter.rotate(-10.3 + flap)

        grad = QLinearGradient(0, -18, w * 0.16, 22)
        grad.setColorAt(0.0, QColor(147, 197, 253, 158))
        grad.setColorAt(0.55, QColor(196, 181, 253, 124))
        grad.setColorAt(1.0, QColor(249, 168, 212, 58))

        path = QPainterPath()
        path.moveTo(0, 0)
        path.cubicTo(w * 0.07, -h * 0.14, w * 0.17, -h * 0.08, w * 0.16, h * 0.02)
        path.cubicTo(w * 0.13, h * 0.06, w * 0.09, h * 0.12, w * 0.03, h * 0.09)
        path.closeSubpath()

        painter.setBrush(QBrush(grad))
        painter.setPen(QPen(QColor(232, 240, 255, 160), 1.1))
        painter.drawPath(path)
        painter.restore()
    painter.restore()


def draw_accessory_front(painter, rect: QRectF, accessory: str, t: float):
    """在角色身体前方绘制配饰（星轨圣环 / 赛博星框 / 星海小冠 / 双子卫星）。"""
    if isinstance(accessory, dict):
        for item in accessory_layers(accessory):
            draw_accessory_front(painter, rect, item, t)
        return
    if not accessory or accessory in ('none', 'wings'):
        return
    w, h = rect.width(), rect.height()
    x0, y0 = rect.left(), rect.top()

    painter.save()
    if accessory == 'halo':
        cx = x0 + w * 0.5
        cy = y0 + h * 0.14 + math.sin(t * 2.6) * 2.4
        rx, ry = w * 0.095, h * 0.030

        # 外发光层
        glow_pen = QPen(QColor(164, 206, 255, 90), 5.0)
        painter.setPen(glow_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(cx, cy), rx, ry)

        # 主渐变光环
        grad = QLinearGradient(cx - rx, cy, cx + rx, cy)
        grad.setColorAt(0.0, QColor('#93c5fd'))
        grad.setColorAt(0.5, QColor('#fef08a'))
        grad.setColorAt(1.0, QColor('#f9a8d4'))
        painter.setPen(QPen(QBrush(grad), 2.2))
        painter.drawEllipse(QPointF(cx, cy), rx, ry)

    elif accessory == 'crown':
        cx = x0 + w * 0.5
        cy = y0 + h * 0.16 + math.sin(t * 3.0) * 1.5
        s = max(0.75, min(1.5, h / 240.0))
        pts = QPolygonF([
            QPointF(cx - 13 * s, cy + 7 * s),
            QPointF(cx - 15 * s, cy - 3 * s),
            QPointF(cx - 5 * s, cy + 2 * s),
            QPointF(cx, cy - 8 * s),
            QPointF(cx + 5 * s, cy + 2 * s),
            QPointF(cx + 15 * s, cy - 3 * s),
            QPointF(cx + 13 * s, cy + 7 * s),
        ])
        # 外发光
        painter.setPen(QPen(QColor(251, 191, 36, 95), 4.0, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolygon(pts)
        # 鎏金本体
        painter.setBrush(QBrush(QColor('#fde68a')))
        painter.setPen(QPen(QColor('#fffbeb'), 1.1))
        painter.drawPolygon(pts)

    elif accessory == 'glasses':
        cy = y0 + h * 0.40
        r = w * 0.036
        left_x = x0 + w * 0.422
        right_x = x0 + w * 0.506
        lens_w = r * 1.95
        lens_h = r * 1.38

        painter.setBrush(QBrush(QColor(147, 197, 253, 46)))
        painter.setPen(QPen(QColor(186, 220, 255, 232), 1.6))
        painter.drawRoundedRect(QRectF(left_x, cy - lens_h * 0.5, lens_w, lens_h), 4.0, 4.0)
        painter.drawRoundedRect(QRectF(right_x, cy - lens_h * 0.5, lens_w, lens_h), 4.0, 4.0)
        painter.drawLine(QPointF(left_x + lens_w, cy), QPointF(right_x, cy))

    elif accessory == 'orbit':
        cx = x0 + w * 0.5
        cy = y0 + h * 0.52
        rx, ry = w * 0.21, h * 0.14
        a1 = t * 1.4
        a2 = a1 + math.pi

        painter.save()
        painter.translate(cx, cy)
        painter.rotate(-10.3)
        painter.setPen(QPen(QColor(206, 220, 255, 68), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(0, 0), rx, ry)
        painter.restore()

        rad = math.radians(-10.3)
        cos_r, sin_r = math.cos(rad), math.sin(rad)
        for angle, fill, glow, spin in (
            (a1, '#f9a8d4', '#f472b6', t * 2.0),
            (a2, '#fde68a', '#fbbf24', -t * 2.0),
        ):
            lx = math.cos(angle) * rx
            ly = math.sin(angle) * ry
            px = cx + lx * cos_r - ly * sin_r
            py = cy + lx * sin_r + ly * cos_r
            _draw_four_point_star(painter, px, py, max(4.8, h * 0.023), spin, fill, glow)

    painter.restore()
