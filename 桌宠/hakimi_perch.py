"""输入栏专用上半身视图；只改变停靠显示，不持有动作、物理或配置状态。"""
import math

from PyQt6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QRegion, QTransform

from hakimi_accessories import draw_accessory_behind, draw_accessory_front
from ui.pet_artwork import PetArtwork


class ComposerPerchView(QObject):
    def __init__(self, pet, features=None):
        super().__init__(pet)
        self.pet = pet
        self.features = features
        self.artwork = PetArtwork(pet)
        self._rest_key = None
        self._rest = None
        self.active, self.closed = False, False
        self.original_mask = QRegion()
        self.label_hidden = True
        pet._composer_perch_view = self
        pet.installEventFilter(self)

    @property
    def rest(self):
        art = self.artwork.baseline()
        key = (art.pixmap.cacheKey(), self.artwork.hand_line())
        if key != self._rest_key:
            self._rest = art.pixmap.copy(0, 0, art.pixmap.width(), key[1])
            self._rest_bounds = QRegion(self._rest.mask()).boundingRect()
            self._rest_key = key
        return self._rest

    @property
    def scale(self):
        art = self.artwork.baseline()
        return art.target.width() / max(1, art.pixmap.width())

    @property
    def canvas(self):
        art = self.artwork.baseline()
        return QRectF(art.target.x(), art.target.y(), art.target.width(),
                      self.rest.height() * art.target.height() / max(1, art.pixmap.height())).toAlignedRect()

    @property
    def anchor_y(self):
        return self.canvas.y() + self.canvas.height()

    @property
    def body_rect(self):
        """手扶素材透明区不参与状态栈定位；保持手部基准，避免动画逐帧跳动。"""
        if self.rest.isNull() or self._rest_bounds.isEmpty():
            return self.canvas.intersected(self.pet.rect())
        canvas, alpha = self.canvas, self._rest_bounds
        sx, sy = canvas.width() / self.rest.width(), canvas.height() / self.rest.height()
        body = QRectF(canvas.x() + alpha.x() * sx, canvas.y() + alpha.y() * sy,
                      alpha.width() * sx, alpha.height() * sy)
        if bool(getattr(self.pet, 'feature_flipped', False)) ^ bool(getattr(self.pet, 'manual_mirrored', False)):
            body.moveLeft(self.pet.width() - body.right())
        return body.toAlignedRect().intersected(self.pet.rect())

    def activate(self):
        if self.closed or self.rest.isNull():
            return False
        if not self.active:
            self.original_mask = QRegion(self.pet.mask())
            label = getattr(self.pet, 'avatar_label', None)
            if label is not None:
                self.label_hidden = (getattr(self.features, '_avatar_was_hidden', False)
                                     if getattr(self.features, '_avatar_hidden_for_overlay', False)
                                     else label.isHidden())
                label.hide()
            self.active = True
        self._mask()
        self.pet.update()
        return True

    def _mask(self):
        # 原生命中区同样止于手部，输入栏下方不会被透明桌宠窗口挡住。
        region = QRegion(QRect(0, 0, self.pet.width(), self.anchor_y + 1))
        if not self.original_mask.isEmpty():
            region &= self.original_mask
        if self.pet.mask() != region:
            self.pet.setMask(region)

    def deactivate(self):
        if not self.active:
            return
        self.active = False
        if self.original_mask.isEmpty():
            self.pet.clearMask()
        else:
            self.pet.setMask(self.original_mask)
        label = getattr(self.pet, 'avatar_label', None)
        if label is not None:
            label.setVisible(not self.label_hidden)
        if label is not None and self.features is not None:
            self.features._avatar_hidden_for_overlay = False
            self.features._overlay_key = None
            self.features._classic_overlay()
        self.pet.update()

    def eventFilter(self, watched, event):
        if self.closed or not self.active or watched is not self.pet:
            return False
        if event.type() == QEvent.Type.Resize:
            self._mask()
        elif event.type() == QEvent.Type.Paint:
            self.paint()
            return True
        return False

    def frame_geometry(self, action, frame):
        """只对明确声明手部锚点的素材切半身，避免按百分比猜测不同动作的手位。"""
        anchor = action.get('meta', {}).get('ComposerPerchAnchor')
        if not isinstance(anchor, (list, tuple)) or len(anchor) != 2:
            return None
        x, y = anchor
        if (any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in anchor)
                or not 0 <= x <= action['frame_w'] or not 0 < y <= action['frame_h']):
            return None
        source = QRectF(frame % action['columns'] * action['frame_w'],
                        frame // action['columns'] * action['frame_h'], action['frame_w'], y)
        target = QRectF(self.pet.width() / 2 - x * self.scale, self.anchor_y - y * self.scale,
                        action['frame_w'] * self.scale, y * self.scale)
        return target, source

    def body_transform(self):
        """绘制与命中共用手线轴心，镜像及Q弹不改变窗口和停靠手线。"""
        transform = QTransform()
        transform.translate(self.pet.width() / 2, self.anchor_y)
        transform.scale(getattr(self.pet, 'play_scale_x', 1.), getattr(self.pet, 'play_scale_y', 1.))
        transform.translate(-self.pet.width() / 2, -self.anchor_y)
        if bool(getattr(self.pet, 'feature_flipped', False)) ^ bool(getattr(self.pet, 'manual_mirrored', False)):
            transform.translate(self.pet.width(), 0)
            transform.scale(-1, 1)
        return transform

    def _fx(self):
        fx = getattr(getattr(self.pet, 'hakimi_local', None), 'fx', None)
        if fx is None:
            fx = getattr(self.pet, '_hakimi_fx_overlay', None)
        return fx if fx is not None and fx.active and not fx.closed else None

    def _own_mapping(self):
        catalog = getattr(self.pet, 'actions', {})
        key = getattr(self.pet, 'current_action_key', None)
        action = catalog.get(key) if isinstance(catalog, dict) else None
        custom = getattr(self.pet, 'feature_resource_pixmap', None)
        if action and (custom is None or custom.isNull()):
            frame = self.pet.current_frame % action['count']
            if hasattr(self.pet, 'current_frame_pixmap_and_source'):
                pixmap, full_src = self.pet.current_frame_pixmap_and_source(frame)
                single_frame = (full_src.x() == 0 and full_src.y() == 0 and pixmap.width() == action['frame_w'])
            else:
                pixmap = self.pet._current_pixmap
                single_frame = False
            geometry = self.frame_geometry(action, frame)
            if geometry:
                src = QRectF(0, 0, geometry[1].width(), geometry[1].height()) if single_frame else geometry[1]
                return geometry[0], pixmap, src
            if key == 'idle':
                # 沿用小七当前待机帧；裁剪高度来自稳定基准，不随呼吸帧改变。
                if single_frame:
                    source = QRectF(0, 0, action['frame_w'], self.rest.height())
                else:
                    source = QRectF(frame % action['columns'] * action['frame_w'],
                                    frame // action['columns'] * action['frame_h'],
                                    action['frame_w'], self.rest.height())
                return QRectF(self.canvas), pixmap, source
        # 无明确手位的动作只回退小七自己的待机，不使用哈基米idle素材。
        return QRectF(self.canvas), self.rest, QRectF(self.rest.rect())

    def frame_mapping(self):
        """实际帧的目标、高清图集、源区域和变换；供绘制及透明命中共同使用。"""
        fx = self._fx()
        if fx is not None:
            return fx.frame_mapping()
        target, pixmap, source = self._own_mapping()
        return target, pixmap, source, self.body_transform()

    def hit_geometry(self):
        """当前帧变换后且止于手线的可见包络；六区语义请用interaction_point。"""
        target, pixmap, source, transform = self.frame_mapping()
        key = (pixmap.cacheKey(), source.x(), source.y(), source.width(), source.height())
        if getattr(self, '_hit_bounds_key', None) != key:
            crop = pixmap.copy(source.toAlignedRect())
            self._hit_bounds = QRegion(crop.mask()).boundingRect() if crop.hasAlphaChannel() else crop.rect()
            self._hit_bounds_key = key
        bounds = self._hit_bounds
        visible = QRectF(target.x() + bounds.x() * target.width() / max(1, source.width()),
                         target.y() + bounds.y() * target.height() / max(1, source.height()),
                         bounds.width() * target.width() / max(1, source.width()),
                         bounds.height() * target.height() / max(1, source.height()))
        return transform.mapRect(visible).intersected(QRectF(self.pet.rect())).intersected(
            QRectF(0, 0, self.pet.width(), self.anchor_y + 1))

    def interaction_point(self, x, y):
        """逆变换到完整原帧归一坐标，保留头脸的全身语义并拒绝手线下方。"""
        point = QPointF(x, y)
        if (not self.active or y > self.anchor_y or not QRectF(self.pet.rect()).contains(point)
                or (not self.pet.mask().isEmpty() and not self.pet.mask().contains(QPoint(int(x), int(y))))):
            return None
        target, pixmap, source, transform = self.frame_mapping()
        inverse, valid = transform.inverted()
        if not valid or target.isEmpty():
            return None
        original = inverse.map(point)
        if not target.contains(original):
            return None
        u = (original.x() - target.x()) / target.width()
        v = (original.y() - target.y()) / target.height()
        px = source.x() + u * source.width()
        py = source.y() + v * source.height()
        if not source.x() <= px < source.x() + source.width() or not source.y() <= py < source.y() + source.height():
            return None
        src_rect = source.toAlignedRect()
        alpha_key = (pixmap.cacheKey(), src_rect.x(), src_rect.y(), src_rect.width(), src_rect.height())
        if getattr(self, '_alpha_key', None) != alpha_key:
            crop = pixmap.copy(src_rect) if src_rect != pixmap.rect() else pixmap
            img = crop.toImage()
            if img.width() > 160 or img.height() > 160:
                img = img.scaled(max(1, img.width() // 4), max(1, img.height() // 4),
                                 Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
            self._alpha_image = img.convertToFormat(QImage.Format.Format_Alpha8)
            self._alpha_key = alpha_key
        ax = int(u * self._alpha_image.width())
        ay = int(v * self._alpha_image.height())
        if (not 0 <= ax < self._alpha_image.width() or not 0 <= ay < self._alpha_image.height()
                or self._alpha_image.pixelColor(ax, ay).alpha() <= 20):
            return None
        fx = self._fx()
        if fx is not None:
            width, height = fx.manifest['frameW'], fx.manifest['frameH']
        else:
            catalog = getattr(self.pet, 'actions', {})
            action = catalog.get(getattr(self.pet, 'current_action_key', None)) if isinstance(catalog, dict) else None
            custom = getattr(self.pet, 'feature_resource_pixmap', None)
            if action and (custom is None or custom.isNull()) and (getattr(self.pet, 'current_action_key', None) == 'idle'
                    or self.frame_geometry(action, 0)):
                width, height = action['frame_w'], action['frame_h']
            else:
                art = self.artwork.baseline()
                width, height = art.pixmap.width(), art.pixmap.height()
        return (px % width / width, py % height / height)

    def hit_test(self, x, y):
        return self.interaction_point(x, y) is not None

    def paint(self):
        fx = self._fx()
        if fx is not None:
            # 唯一停靠绘制入口先推进一次；结束/中断时本次直接绘回当前小七。
            fx.tick(repaint=False)
        label = getattr(self.pet, 'avatar_label', None)
        if label is not None:
            label.hide()
            overlay = getattr(self.features, 'resource_overlay', None)
            if overlay is not None:
                overlay.hide()
        painter = QPainter(self.pet)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.pet.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setClipRect(QRect(0, 0, self.pet.width(), self.anchor_y + 1))
        local = getattr(self.pet, 'hakimi_local', None)
        if local is not None:
            local.controls.play.paint_background(painter)
        painter.save()
        # 停靠互动围绕手部基准缩放，手线与窗口位置保持不变。
        fx = self._fx()
        if fx is not None:
            fx.draw_frame(painter)
        else:
            target, pixmap, source, transform = self.frame_mapping()
            painter.setTransform(transform, True)
            accessory = getattr(self.pet, 'equipped_accessory', 'none')
            clock = getattr(self.pet, 'time_counter', 0)
            draw_accessory_behind(painter, target, accessory, clock)
            # 始终直接采样高清源，Qt按真实绘制设备的DPR输出，避免1x预缩放损失。
            painter.drawPixmap(target, pixmap, source)
            draw_accessory_front(painter, target, accessory, clock)
        painter.restore()
        for particle in getattr(self.pet, 'particles', ()):
            color = QColor(particle.color)
            color.setAlpha(max(0, min(255, int(particle.alpha))))
            painter.setPen(color)
            painter.setFont(QFont('Segoe UI Emoji', int(particle.size)))
            painter.drawText(int(particle.x), int(particle.y), particle.char)
        painter.end()

    def close(self):
        if self.closed:
            return
        self.deactivate()
        self.closed = True
        self.pet.removeEventFilter(self)
        if getattr(self.pet, '_composer_perch_view', None) is self:
            self.pet._composer_perch_view = None
