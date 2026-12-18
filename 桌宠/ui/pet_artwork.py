"""小七本体的基准帧与稳定包络，不受呼吸、瞬时动作或倾斜影响。"""
from dataclasses import dataclass

from PyQt6.QtCore import QRect, QRectF
from PyQt6.QtGui import QPixmap, QRegion


@dataclass
class Artwork:
    pixmap: QPixmap
    target: QRectF
    alpha: QRect

    def body_rect(self):
        sx = self.target.width() / max(1, self.pixmap.width())
        sy = self.target.height() / max(1, self.pixmap.height())
        return QRectF(self.target.x() + self.alpha.x() * sx, self.target.y() + self.alpha.y() * sy,
                      self.alpha.width() * sx, self.alpha.height() * sy)


class PetArtwork:
    def __init__(self, pet):
        self.pet = pet
        self.key = None
        self.cached = None

    def baseline(self):
        pet = self.pet
        custom = getattr(pet, 'feature_resource_pixmap', None)
        custom = custom if custom is not None and not custom.isNull() else None
        catalog = getattr(pet, 'actions', {})
        idle = catalog.get('idle') if isinstance(catalog, dict) else None
        label = getattr(pet, 'avatar_label', None)
        original = label.pixmap() if label is not None else None
        key = (pet.width(), pet.height(), getattr(pet, 'scale_factor', 1),
               idle['path'] if idle else None, custom.cacheKey() if custom else None,
               original.cacheKey() if original is not None else None)
        if self.cached is not None and key == self.key:
            return self.cached
        if idle:
            # 只在角色/尺寸/资源变化时取自身待机第0帧，不读当前动画帧。
            pixmap = custom or pet._sheet_cache.get(idle['path']).copy(0, 0, idle['frame_w'], idle['frame_h'])
            target = QRectF(15, 15, int(idle['frame_w'] * pet.scale_factor),
                            int(idle['frame_h'] * pet.scale_factor))
        else:
            pixmap = custom or original or QPixmap()
            ratio = min(label.width() / max(1, pixmap.width()), label.height() / max(1, pixmap.height())) if label else 1
            width, height = pixmap.width() * ratio, pixmap.height() * ratio
            target = QRectF((pet.width() - width) / 2, 5 + (label.height() - height) / 2 if label else 5,
                            width, height)
        alpha = QRegion(pixmap.mask()).boundingRect() if pixmap.hasAlphaChannel() else pixmap.rect()
        self.key, self.cached = key, Artwork(pixmap, target, alpha)
        return self.cached

    def hand_line(self):
        art = self.baseline()
        # 已对照本体素材：动态待机合手位约y239；经典默认立绘在腰/手位裁剪。
        fraction = .72 if isinstance(getattr(self.pet, 'actions', None), dict) else .46
        return max(1, min(art.pixmap.height(), round(art.alpha.y() + art.alpha.height() * fraction)))

    def body_rect(self):
        body = self.baseline().body_rect()
        if bool(getattr(self.pet, 'feature_flipped', False)) ^ bool(getattr(self.pet, 'manual_mirrored', False)):
            body.moveLeft(self.pet.width() - body.right())
        return body.toAlignedRect().intersected(self.pet.rect())
