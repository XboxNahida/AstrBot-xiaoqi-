"""独立本地互动装配；原业务状态只读，所有临时显示均可取消。"""
import time

from PyQt6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import QApplication

from hakimi_fx import HakimiFxOverlay
from hakimi_gestures import HakimiGestureController
from hakimi_sound import InteractionSound


class LocalHakimiInteractions(QObject):
    def __init__(self, controls):
        super().__init__(controls.theme)
        self.controls, self.theme = controls, controls.theme
        self.pet, self.controller = controls.pet, controls.controller
        self.closed, self.epoch = False, 0
        self.pet.hakimi_local = self
        self.press = None
        self._click_releasing = False
        self._pending_feedback = []
        self._wand_button = None
        self._wand_context_suppressed = False
        self.context = self._context()
        self.fx = HakimiFxOverlay(self.pet, controller=self.controller,
                                 blocked=lambda: self.blocked(playback=True), context=self._context)
        self.gestures = HakimiGestureController(
            self.pet, self.queue_feedback, blocked=lambda: self.blocked(gesture=True),
            geometry=self._gesture_geometry, normalized_point=self._interaction_point,
            on_cat=self._on_cat, hover_events=True)
        self.sound = InteractionSound(self.theme, controls.sound_enabled,
            lambda: getattr(self.controller.features, 'cfg', {}).get('sound', {}).get('volume', 40) / 100)
        from hakimi_drag import DragFeedback
        self.drag_feedback = DragFeedback(self)
        # 最后安装观察器，物理过滤器吞事件前先记下输入，但不接受/吞掉原事件。
        QTimer.singleShot(0, self._install)
        self.pet.interaction_released.connect(self._flush_feedback)

    def _gesture_geometry(self):
        perch = self.theme.perch_view
        if perch.active:
            return perch.hit_geometry()
        target, _pixmap, _source, transform = self._frame_mapping()
        return transform.mapRect(target)

    def _frame_mapping(self):
        """非停靠也按当前实际帧/变换采样，避免动作中仍命中待机的透明轮廓。"""
        if self.fx.active:
            return self.fx.frame_mapping()
        art = self.controls.play.artwork.baseline()
        catalog = getattr(self.pet, 'actions', {})
        action = catalog.get(getattr(self.pet, 'current_action_key', None)) if isinstance(catalog, dict) else None
        custom = getattr(self.pet, 'feature_resource_pixmap', None)
        if action:
            target = QRectF(15, 15, int(action['frame_w'] * self.pet.scale_factor),
                            int(action['frame_h'] * self.pet.scale_factor))
            if custom is not None and not custom.isNull():
                pixmap, source = custom, QRectF(custom.rect())
            elif hasattr(self.pet, 'current_frame_pixmap_and_source'):
                pixmap, source = self.pet.current_frame_pixmap_and_source(self.pet.current_frame)
            else:
                frame = self.pet.current_frame % action['count']
                pixmap = self.pet._current_pixmap
                source = QRectF(frame % action['columns'] * action['frame_w'],
                                frame // action['columns'] * action['frame_h'], action['frame_w'], action['frame_h'])
        else:
            pixmap, target = art.pixmap, QRectF(art.target)
            source = QRectF(pixmap.rect())
            if custom is None or custom.isNull():
                target.moveTop(self.pet.avatar_label.y())
        return target, pixmap, source, self.fx.body_transform()

    def _interaction_point(self, x, y):
        perch = self.theme.perch_view
        if perch.active:
            return perch.interaction_point(x, y)
        point = QPointF(x, y)
        if (not self.pet.rect().contains(point.toPoint())
                or (not self.pet.mask().isEmpty() and not self.pet.mask().contains(point.toPoint()))):
            return None
        target, pixmap, source, transform = self._frame_mapping()
        inverse, valid = transform.inverted()
        if pixmap.isNull() or not valid or target.isEmpty():
            return None
        point = inverse.map(point)
        if not target.contains(point):
            return None
        u, v = (point.x() - target.x()) / target.width(), (point.y() - target.y()) / target.height()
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
        return u, v

    def _on_cat(self, x, y):
        return self._interaction_point(x, y) is not None

    def _install(self):
        if not self.closed:
            coordinator = getattr(self.theme, 'interactions', None)
            if coordinator is not None:
                self.gestures.unlocked_eggs.update(coordinator.store.data['local_care']['unlockedEggs'])
            self.pet.removeEventFilter(self.gestures)
            self.pet.installEventFilter(self.gestures)
            self.pet.installEventFilter(self)

    def _context(self):
        return (self.theme.perch_view.active, self.theme.detached,
                getattr(self.pet, 'current_action_key', None), self.pet.size(),
                getattr(getattr(self.pet, 'feature_resource_pixmap', None), 'cacheKey', lambda: None)())

    def click_pending(self):
        return (self.press is not None or self._click_releasing) and not self.gestures.press_moved

    def blocked(self, gesture=False, playback=False):
        if self.closed or not self.pet.isVisible():
            return True
        if self.pet.windowFlags() & Qt.WindowType.WindowTransparentForInput:
            return True
        pet_flags = ('_thinking_active', 'feature_sleeping', '_desktop_running', '_menu_open',
                     'feature_motion_active', '_desktop_auto_moving')
        if not gesture and not (playback and self.click_pending()):
            pet_flags += ('is_dragging', 'feature_motion_input')
        return bool(getattr(self.controller, '_is_analyzing', False)
                    or any(getattr(self.pet, k, False) for k in pet_flags)
                    or any(getattr(getattr(self.controller, k, None), 'busy', False) for k in
                           ('screenshot_qa', 'desktop_control', 'live_voice', 'voice_input'))
                    or QApplication.activePopupWidget() is not None
                    or (gesture and getattr(self.pet, 'wand_mode', False)))

    def queue_feedback(self, **values):
        self._adopt_context()
        if self.closed:
            return
        if (getattr(self.pet, 'is_dragging', False) or getattr(self.pet, 'feature_motion_input', False)):
            # 等现有widget/物理层真实释放信号；不再增加两轮事件循环延时。
            self._pending_feedback.append((self.epoch, values))
            self._pending_feedback = self._pending_feedback[-8:]
        else:
            self.feedback(**values)

    def _flush_feedback(self):
        if not getattr(self.pet, 'feature_motion_input', False) and not getattr(self.pet, 'is_dragging', False):
            self._click_releasing = False
        if self.closed or self.blocked():
            return
        pending, self._pending_feedback = self._pending_feedback, []
        for epoch, values in pending:
            if epoch == self.epoch:
                self.feedback(**values)

    def feedback(self, **values):
        if self.blocked():
            return False
        self._adopt_context()
        clip = values.get('clip')
        if clip:
            self.fx.request(clip)
        text = values.get('text')
        if text:
            tone = 'egg' if values.get('easter_egg') else values.get('tone', '')
            if tone:
                self.pet.show_critique(text, tone=tone)
            else:
                self.pet.show_critique(text)
        receive = getattr(self.controls.play, 'receive_feedback', None)
        if receive:
            receive(**values)
        if values.get('sound'):
            self.sound.play(values['sound'], index=values.get('sound_index', 0))
        coordinator = getattr(self.theme, 'interactions', None)
        if coordinator is not None and (values.get('reward') or values.get('easter_egg')):
            reward = values.get('reward')
            egg = values.get('easter_egg') or (reward if isinstance(reward, str) else None)
            coordinator.reward_local(reward if isinstance(reward, dict) else None, egg)
            if egg:
                self.gestures.unlocked_eggs.add(egg)
        return True

    def _adopt_context(self):
        context = self._context()
        if context != self.context:
            self.cancel('context-changed')
            self.context = context

    def cancel(self, reason='cancelled'):
        self.epoch += 1
        self._click_releasing = False
        self._pending_feedback.clear()
        self.fx.cancel(reason)
        self.gestures.reset()
        self.controls.play.cancel()
        self.sound.stop()

    def tick(self):
        if self.closed:
            return
        context = self._context()
        if context != self.context or self.blocked(playback=True):
            self.cancel('context-or-business-changed')
        self.context = context

    def playing_effects(self):
        play = self.controls.play
        return bool(play.flights or play.notes or play.particles or play.buff_kind or play.egg_fx)

    def eventFilter(self, watched, event):
        if watched is not self.pet or self.closed:
            return False
        kind = event.type()
        if not getattr(self.pet, 'wand_mode', False):
            self.drag_feedback.observe(event)
        if kind == QEvent.Type.ContextMenu and self._wand_context_suppressed:
            self._wand_context_suppressed = False
            event.accept()
            return True
        mouse_press = kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)
        if mouse_press:
            # 新的按下事件与上一轮右键退出无关，不吞掉之后的正常菜单。
            self._wand_context_suppressed = False
        if getattr(self.pet, 'wand_mode', False):
            if mouse_press and event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
                self._wand_button = event.button()
                self.press = None
                self.gestures.reset()
                if event.button() == Qt.MouseButton.RightButton:
                    self._wand_context_suppressed = True
                    self.controls.play.set_wand(False)
                elif not self.blocked():
                    self.controls.play.pounce(QPointF(event.globalPosition()), now=time.monotonic())
                event.accept()
                return True
            if kind == QEvent.Type.MouseMove and event.buttons() & Qt.MouseButton.LeftButton:
                event.accept()
                return True
        if kind == QEvent.Type.MouseButtonRelease and self._wand_button == event.button():
            self._wand_button = None
            event.accept()
            return True
        if (kind == QEvent.Type.Paint and hasattr(self.pet, 'avatar_label')
                and not self.fx.active and not self.theme.perch_view.active):
            painter = QPainter(self.pet)
            self.controls.play.paint_background(painter)
            painter.end()
        elif kind in (QEvent.Type.Hide, QEvent.Type.Close):
            self.cancel('window-hidden')
        elif kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            self._click_releasing = False
            self.press = QPointF(event.globalPosition()) if event.button() == Qt.MouseButton.LeftButton else None
        elif kind == QEvent.Type.MouseMove and self.press is not None:
            if (event.globalPosition() - self.press).manhattanLength() >= QApplication.startDragDistance():
                self.cancel('dragging')
                self.press = None
        elif kind == QEvent.Type.MouseButtonRelease:
            self._click_releasing = (self.press is not None and not self.gestures.press_moved
                and (event.globalPosition() - self.press).manhattanLength() < QApplication.startDragDistance())
            self.press = None
        return False

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.drag_feedback.reset()
        self.pet.interaction_released.disconnect(self._flush_feedback)
        self.cancel('closed')
        self.gestures.close()
        self.fx.close()
        self.sound.close()
        self.pet.removeEventFilter(self)
        if getattr(self.pet, 'hakimi_local', None) is self:
            self.pet.hakimi_local = None
