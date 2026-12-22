"""哈基米专属互动的临时帧覆盖；不接管小七动作与业务忙碌状态。"""
import json
import math
import time
from collections import OrderedDict
from pathlib import Path

from PyQt6.QtCore import QEvent, QObject, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QPainter, QPixmap, QRegion, QTransform

from app_paths import ASSETS_DIR
from pet_actions import LowMemFrameReader

INTERACTION_CLIPS = frozenset({
    'click_happy', 'click_shy', 'click_tickle', 'click_tsundere', 'click_wave',
    'eat_token', 'drag', 'move_step', 'turn', 'work_think', 'work_tool',
    'work_wait', 'work_result', 'work_success', 'work_error',
})


class HakimiFxOverlay(QObject):
    """覆盖 QWidget 的 Paint，播完一轮或业务中断后恢复当前小七。

    ``context`` 返回可比较的停靠/角色标记；变化时自动中断。
    模型请求、手动换装、停靠等入口应先显式 ``cancel(reason)``，
    以覆盖同名动作重启或同一轮事件中切换又恢复等无法轮询识别的情况。
    ``blocked`` 可附加原业务的运动/菜单等保护，不修改任何业务状态。
    """
    finished = pyqtSignal(str)

    def __init__(self, pet, *, controller=None, blocked=None, context=None,
                 assets_dir=None, clock=None, transform=None):
        super().__init__(pet)
        self.pet = pet
        self.controller = controller
        self.blocked = blocked
        self.context = context
        self.transform = transform
        self.clock = clock or time.monotonic
        self.assets_dir = Path(assets_dir or Path(ASSETS_DIR) / 'hakimi_fx')
        self.manifest = {}
        self.active = False
        self.closed = False
        self.current_clip = None
        self.started_at = None
        self.frame_index = 0
        self.fps = 0.
        self.loops = 0
        self._sheets = {}
        self._sheet_cache = OrderedDict()
        self._frame_reader = LowMemFrameReader(max_frames=4, prefetch_ahead=2)
        self._frame_pixmap = None
        self._streaming_frames = False
        self._pending_clip = None
        self._labels = []
        self._baseline = None
        self._generation = 0
        self._clip_bounds = {}
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        try:
            self.manifest = json.loads((self.assets_dir / 'sheets' / 'manifest.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            pass
        pet._hakimi_fx_overlay = self
        pet.installEventFilter(self)

    def _busy(self):
        local = getattr(self.pet, 'hakimi_local', None)
        click_pending = bool(getattr(local, 'click_pending', lambda: False)())
        if any(bool(getattr(self.pet, key, False)) for key in
               ('_thinking_active', '_request_thinking_active', '_starting_desktop_move')):
            return True
        if not click_pending and any(bool(getattr(self.pet, key, False)) for key in ('is_dragging', 'feature_motion_input')):
            return True
        if bool(getattr(self.controller, '_is_analyzing', False)):
            return True
        try:
            return bool(self.blocked and self.blocked())
        except (RuntimeError, AttributeError):
            return True

    def _context_key(self):
        return (getattr(self.pet, 'current_action_key', None),
                getattr(self.pet, 'current_filename', None),
                self.pet.width(), self.pet.height(),
                self.context() if self.context else None)

    def _valid_clip(self, clip):
        if clip not in INTERACTION_CLIPS:
            return False
        try:
            manifest = self.manifest
            meta = manifest['clips'][clip]
            dimensions = [manifest[key] for key in
                          ('cols', 'rows', 'framesPerSheet', 'frames', 'frameW', 'frameH')]
            if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0
                   for value in dimensions):
                return False
            fps = float(meta['fps'])
            if not math.isfinite(fps) or fps <= 0:
                return False
            cols, rows, per_sheet, frames, _, _ = dimensions
            if per_sheet > cols * rows or len(meta['files']) < math.ceil(frames / per_sheet):
                return False
            # 素材必须来自独立资源目录，不能借 manifest 越界读取外部路径。
            root = (self.assets_dir / 'sheets').resolve()
            for filename in meta['files']:
                path = (root / filename).resolve()
                if path.parent != root or not path.is_file():
                    return False
        except (KeyError, TypeError, ValueError, OSError):
            return False
        return True

    def play(self, clip):
        """按 manifest 帧率播放一轮；忙碌、素材缺失或已关闭时返回 False。"""
        if self.closed or self._busy() or not self._valid_clip(clip):
            return False
        generation = self._generation
        self.cancel('replaced')
        # finished 是同步 Qt 信号；回调可能关闭、切业务锁或发起更新的播放。
        if self.closed or self._busy() or self._generation != generation + 1:
            return False
        self.current_clip = clip
        frames_dir = self._clip_frames_dir(clip)
        if frames_dir is not None:
            self._streaming_frames = True
            self._sheets.clear()
            self._sheet_cache.clear()
            if not self._load_stream_frame(0):
                self.current_clip = None
                self._streaming_frames = False
                return False
        else:
            self._streaming_frames = False
            if not self._load_sheet(0):
                self.current_clip = None
                return False
        self.frame_target()
        self.frame_index = 0
        self.fps = float(self.manifest['clips'][clip]['fps'])
        self.loops = 1
        self.started_at = self.clock()
        self._baseline = self._context_key()
        self._labels = []
        labels = [getattr(self.pet, 'avatar_label', None)]
        features = getattr(self.controller, 'features', None)
        labels.append(getattr(features, 'resource_overlay', None))
        for label in labels:
            if label is not None:
                self._labels.append((label, label.isHidden()))
                label.hide()
        self.active = True
        # 轮询也检查忙锁；绘制帧号始终由单调时钟计算，丢帧不会拉长动画。
        self.timer.start(max(1, min(33, round(1000 / self.fps))))
        self.pet.update()
        return True

    def request(self, clip):
        """连点合并最新动作意图；同动作不回零，台词/计数仍由调用方立即处理。"""
        if self.closed or self._busy() or not self._valid_clip(clip):
            return False
        if not self.active:
            return self.play(clip)
        self._pending_clip = (clip, self.clock()) if clip != self.current_clip else None
        return True

    def _low_memory_enabled(self):
        if hasattr(self.pet, 'low_memory_mode'):
            return bool(self.pet.low_memory_mode)
        cfg = getattr(self.pet, 'config_mgr', None)
        if cfg is not None and hasattr(cfg, 'get'):
            return bool(cfg.get('low_memory_mode', True))
        return True

    def _clip_frames_dir(self, clip):
        if not self._low_memory_enabled():
            return None
        frames_dir = self.assets_dir / 'frames' / clip
        if frames_dir.is_dir() and (frames_dir / '000.webp').is_file():
            return frames_dir
        return None

    def _load_stream_frame(self, frame_idx):
        frames_dir = self.assets_dir / 'frames' / self.current_clip
        try:
            image = self._frame_reader.get_frame(frames_dir, frame_idx, self.manifest['frames'])
            if (image.isNull() or image.width() != self.manifest['frameW']
                    or image.height() != self.manifest['frameH']):
                self._frame_pixmap = None
                return False
        except (KeyError, TypeError, ValueError):
            self._frame_pixmap = None
            return False
        self._frame_pixmap = image
        return True

    def _load_sheet(self, index):
        if index in self._sheets:
            return True
        try:
            filename = self.manifest['clips'][self.current_clip]['files'][index]
            path = str(self.assets_dir / 'sheets' / filename)
            image = self._sheet_cache.get(path)
            if image is None:
                image = QPixmap(path)
            if (image.isNull() or image.width() != self.manifest['cols'] * self.manifest['frameW']
                    or image.height() != self.manifest['rows'] * self.manifest['frameH']):
                self._sheets.clear()
                return False
            self._sheet_cache[path] = image
            self._sheet_cache.move_to_end(path)
            # 两张约92MB上限，快速来回点击不重复解码46MB精灵图。
            while len(self._sheet_cache) > 2:
                self._sheet_cache.popitem(last=False)
        except (KeyError, IndexError, TypeError):
            self._sheets.clear()
            return False
        # 原表每张约 46 MB；仅保留当前一张，不预解码全部动作。
        self._sheets = {index: image}
        return True

    def tick(self, *, repaint=True):
        """推进一次单调时钟；可用于无显示器、无音频的确定性验证。"""
        if self.closed or not self.active:
            return
        if self._busy() or self._context_key() != self._baseline:
            self.cancel('business-interrupted', repaint=repaint)
            return
        now = self.clock()
        elapsed = max(0., now - self.started_at)
        frame = int(elapsed * self.fps)
        pending = self._pending_clip
        if pending and now - pending[1] > .35:
            self._pending_clip = None  # 不在用户停止互动后补播过期动作。
        elif pending and elapsed >= .16 and frame >= 2:
            self.play(pending[0])
            return
        if frame >= self.manifest['frames'] * self.loops:
            self.cancel('finished', repaint=repaint)
            return
        self.frame_index = frame % self.manifest['frames']
        if self._streaming_frames:
            if not self._load_stream_frame(self.frame_index):
                self.cancel('resource-unavailable', repaint=repaint)
                return
        elif not self._load_sheet(self.frame_index // self.manifest['framesPerSheet']):
            self.cancel('resource-unavailable', repaint=repaint)
            return
        self._hide_labels()
        if repaint:
            self.pet.update()

    def _hide_labels(self):
        for label, _ in self._labels:
            label.hide()

    def cancel(self, reason='cancelled', *, repaint=True):
        """释放临时帧和计时器，保留底层小七动作、业务锁及位置。"""
        was_active = self.active
        self._generation += 1
        self.active = False
        self.timer.stop()
        self.current_clip = None
        self.started_at = None
        self.frame_index = 0
        self.fps = 0.
        self.loops = 0
        self._baseline = None
        self._sheets.clear()
        self._frame_pixmap = None
        self._streaming_frames = False
        self._pending_clip = None
        if reason != 'replaced':
            self._sheet_cache.clear()
            self._frame_reader.clear()
        for label, hidden in self._labels:
            label.setVisible(not hidden)
        self._labels.clear()
        if was_active:
            if repaint:
                self.pet.update()
            self.finished.emit(reason)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.cancel('closed')
        self.pet.removeEventFilter(self)
        if getattr(self.pet, '_hakimi_fx_overlay', None) is self:
            self.pet._hakimi_fx_overlay = None

    def eventFilter(self, watched, event):
        if self.closed or not self.active or watched is not self.pet:
            return False
        kind = event.type()
        if kind in (QEvent.Type.Close, QEvent.Type.Hide):
            self.cancel('window-changed')
        elif kind == QEvent.Type.Resize and self._context_key() != self._baseline:
            self.cancel('resized')
        elif kind == QEvent.Type.MouseMove and event.buttons() & Qt.MouseButton.LeftButton:
            local = getattr(self.pet, 'hakimi_local', None)
            if not getattr(local, 'click_pending', lambda: False)():
                self.cancel('dragging')
        elif kind == QEvent.Type.Paint:
            # 停靠统一交给ComposerPerchView绘制；安装顺序不会改变覆盖优先级。
            perch = self._perch_view()
            if perch is not None and hasattr(perch, 'frame_mapping'):
                return False
            self.tick(repaint=False)
            if self.active:
                self.paint()
                return True
        return False

    def paint(self):
        """仅替换人物帧，沿用动态版的物理变换，不改变真实窗口几何。"""
        self._hide_labels()
        painter = QPainter(self.pet)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.pet.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        local = getattr(self.pet, 'hakimi_local', None)
        if local is not None:
            local.controls.play.paint_background(painter)
        self.draw_frame(painter)
        painter.end()

    def _perch_view(self):
        perch = getattr(self.pet, '_composer_perch_view', None)
        if perch is None:
            perch = getattr(getattr(self.controller, 'theme_link', None), 'perch_view', None)
        return perch if perch is not None and perch.active else None

    def frame_mapping(self):
        """返回真实高清图集映射，绘制与命中不另做逻辑像素预缩放。"""
        manifest = self.manifest
        if self._streaming_frames and self._frame_pixmap is not None:
            source = QRectF(0, 0, manifest['frameW'], manifest['frameH'])
            return self.frame_target(), self._frame_pixmap, source, self.body_transform()
        local = self.frame_index % manifest['framesPerSheet']
        source = QRectF(local % manifest['cols'] * manifest['frameW'],
                        local // manifest['cols'] * manifest['frameH'],
                        manifest['frameW'], manifest['frameH'])
        sheet = self._sheets[self.frame_index // manifest['framesPerSheet']]
        return self.frame_target(), sheet, source, self.body_transform()

    def draw_frame(self, painter):
        """只在调用方的画笔中绘制，不清屏、推进时钟或创建第二个QPainter。"""
        self._hide_labels()
        target, sheet, source, transform = self.frame_mapping()
        painter.save()
        painter.setTransform(transform, True)
        from hakimi_accessories import draw_accessory_behind, draw_accessory_front
        accessory = getattr(self.pet, 'equipped_accessory', 'none')
        draw_accessory_behind(painter, target, accessory, self.clock())
        painter.drawPixmap(target, sheet, source)
        draw_accessory_front(painter, target, accessory, self.clock())
        painter.restore()

    def frame_target(self):
        """按首帧可见角色等比匹配自身包络，透明留白不再把经典版缩成小点。"""
        if self.current_clip not in self._clip_bounds:
            if self._streaming_frames and self._frame_pixmap is not None:
                frame = self._frame_pixmap
            else:
                frame = self._sheets[0].copy(0, 0, self.manifest['frameW'], self.manifest['frameH'])
            bounds = QRegion(frame.mask()).boundingRect() if frame.hasAlphaChannel() else frame.rect()
            self._clip_bounds[self.current_clip] = bounds if not bounds.isEmpty() else frame.rect()
        bounds = QRectF(self._clip_bounds[self.current_clip])
        local = getattr(self.pet, 'hakimi_local', None)
        perch = self._perch_view()
        if perch is not None and hasattr(perch, 'artwork'):
            # 停靠镜像由body_transform统一执行，目标基准不能先镜像一次而产生二次偏移。
            body = perch.artwork.baseline().body_rect()
        else:
            body = QRectF(local.controls.play.artwork.body_rect() if local is not None else self.pet.rect())
        scale = min(body.width() / max(1, bounds.width()), body.height() / max(1, bounds.height()))
        if local is not None or (perch is not None and hasattr(perch, 'artwork')):
            # 为原版弹簧的横向挤压留出余量，尤其是几乎无透明边距的经典窗口。
            scale = min(scale, self.pet.width() / (bounds.width() * 1.16))
        return QRectF(body.center().x() - bounds.center().x() * scale,
                      body.bottom() - (bounds.y() + bounds.height()) * scale,
                      self.manifest['frameW'] * scale, self.manifest['frameH'] * scale)

    def body_transform(self):
        """动态沿用本体物理；经典沿用原覆盖的脚底轴心，停靠沿手部轴心。"""
        if self.transform is not None:
            result = self.transform()
            if result is not None:
                return result
        pet = self.pet
        perch = self._perch_view()
        perched = perch is not None
        dynamic = getattr(pet, '_body_transform', None)
        if dynamic is not None and not perched:
            return dynamic()
        transform = QTransform()
        cx, cy = pet.width() / 2, perch.anchor_y if perched else pet.height() - 5
        # 与 ComposerPerchView 一致：停靠不使用偏移/倾斜，手线锚点保持不动。
        if not perched:
            transform.translate(getattr(pet, 'play_offset_x', 0.), getattr(pet, 'play_offset_y', 0.))
        transform.translate(cx, cy)
        if not perched:
            transform.rotate(getattr(pet, 'play_tilt', 0.))
        transform.scale(getattr(pet, 'play_scale_x', 1.), getattr(pet, 'play_scale_y', 1.))
        transform.translate(-cx, -cy)
        if bool(getattr(pet, 'feature_flipped', False)) ^ bool(getattr(pet, 'manual_mirrored', False)):
            transform.translate(pet.width(), 0)
            transform.scale(-1, 1)
        return transform
