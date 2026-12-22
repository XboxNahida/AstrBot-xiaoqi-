import os
import sys
import time
import math
import random
from PyQt6.QtWidgets import QWidget, QMenu, QApplication
from PyQt6.QtCore import Qt, QTimer, QRect, QRectF, QPoint, pyqtSignal
from PyQt6.QtGui import QPainter, QPixmap, QColor, QFont, QCursor, QTransform, QAction

from app_paths import ASSETS_DIR
from config_manager import ConfigManager
from hakimi_accessories import ACCESSORY_NAMES, draw_accessory_behind, draw_accessory_front
from pet_actions import ActionSheetCache, LEGACY_ACTIONS, LowMemFrameReader, action_frames_dir, load_action_catalog
from ui.dynamic_bubble_widget import DynamicSpeechBubble
from ui.interaction_dialog import InteractionDialog

DYNAMIC_ACTIONS_DIR = os.path.join(ASSETS_DIR, "dynamic_actions")

ACTION_DEFS = LEGACY_ACTIONS

class FloatingParticle:
    def __init__(self, x, y):
        self.x = x + random.uniform(-18, 18)
        self.y = y + random.uniform(-8, 8)
        self.vx = random.uniform(-1.0, 1.0)
        self.vy = random.uniform(-3.2, -1.6)
        self.alpha = 255.0
        self.size = random.uniform(15, 23)
        self.char = random.choice(["♥", "✨", "🌸", "⭐", "✦"])
        self.color = random.choice([
            QColor(255, 105, 180),
            QColor(255, 182, 193),
            QColor(255, 215, 0),
            QColor(186, 85, 211),
            QColor(147, 112, 219)
        ])

    def update(self):
        self.x += self.vx
        self.y += self.vy
        self.alpha -= 5.5
        return self.alpha > 0

class DynamicDesktopPetWidget(QWidget):
    open_settings = pyqtSignal()
    request_critique = pyqtSignal()
    interaction_released = pyqtSignal()
    user_replied = pyqtSignal(str)
    toggle_tts = pyqtSignal()
    toggle_auto = pyqtSignal()
    quit_app = pyqtSignal()

    def __init__(self, parent=None, *, config_mgr=None):
        super().__init__(parent)
        self.config_mgr = config_mgr if config_mgr is not None else ConfigManager()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        target_h = int(self.config_mgr.get("target_height", 240))
        self.dynamic_fps = int(self.config_mgr.get("dynamic_fps", 15))
        self.playback_speed_multiplier = self.dynamic_fps / 12.0
        self.last_critique_text = ""
        self.equipped_accessory = "none"
        self.wand_mode = False
        self._last_wand_spark = 0.0
        self._buff_kind = ""
        self._buff_until = 0.0
        self._float_offset_y = 0.0
        self._tail_poke_count = 0
        self._tail_poke_at = 0.0

        # Action cache
        self.actions = {}
        self.low_memory_mode = bool(self.config_mgr.get("low_memory_mode", True))
        self._sheet_cache = ActionSheetCache(max_entries=2)
        self._frame_reader = LowMemFrameReader(max_frames=6, prefetch_ahead=2)
        self._load_actions()

        self.current_action_key = "idle" if "idle" in self.actions else next(iter(self.actions), "idle")
        current = self.actions.get(self.current_action_key)
        base_h = float(current["frame_h"]) if current and current.get("frame_h") else 360.0
        self.scale_factor = max(0.30, min(2.30, target_h / base_h))
        self._current_pixmap = self._load_action_pixmap(current, 0) if current else QPixmap()
        self._loop_override = None
        self.current_frame = 0
        self.frame_accumulator = 0.0
        self.last_update_time = time.perf_counter()

        # 60 FPS Physics State
        self.is_dragging = False
        self._drag_pos = QPoint()
        self.last_global_pos = QPoint()
        self.velocity_x = 0.0
        self.tilt_angle = 0.0
        self.target_tilt = 0.0
        self.scale_y_ease = 1.0
        self.scale_x_ease = 1.0
        self.particles = []
        self._last_happy_feedback_at = float("-inf")
        self.time_counter = 0.0
        self._thinking_active = False
        self._request_thinking_active = False
        self._starting_desktop_move = False
        self._menu_open = False
        self._last_random_key = None
        self._click_count = 0
        self._click_started_at = 0.0
        self._press_global = None
        self._press_moved = False
        self.configure_random_playback(
            self.config_mgr.get("random_actions_enabled", True),
            self.config_mgr.get("random_action_interval", 5),
        )

        # Sub-widgets: Compact Bubble & Interaction Dialog
        self.bubble = DynamicSpeechBubble()
        self.bubble.clicked.connect(self.reopen_last_bubble)

        self.interaction_dialog = InteractionDialog()
        self.interaction_dialog.user_replied.connect(self.user_replied.emit)

        # Place initially at bottom-right
        self._apply_size()
        self._place_at_bottom_right()

        # 60 FPS Render & Physics Loop (16ms)
        self.physics_timer = QTimer(self)
        self.physics_timer.timeout.connect(self._step_60fps)
        self.physics_timer.start(16)

    def _load_actions(self):
        self.actions = load_action_catalog(ASSETS_DIR)
        print(f"[DynamicPet] Loaded {len(self.actions)} dynamic animation action packs.")

    def _load_action_pixmap(self, act, frame_idx=0, *, loop_start=0, loop_end=None):
        if not act:
            return QPixmap()
        if self.low_memory_mode:
            frames_dir = action_frames_dir(act)
            if frames_dir is not None:
                return self._frame_reader.get_frame(
                    frames_dir, frame_idx, act["count"],
                    loop_start=loop_start, loop_end=loop_end,
                )
        return self._sheet_cache.get(act["path"])

    def is_single_frame_pixmap(self, act=None):
        act = act or self.actions.get(self.current_action_key)
        return bool(self.low_memory_mode and act and action_frames_dir(act) is not None)

    def current_frame_pixmap_and_source(self, frame_idx=None):
        act = self.actions.get(self.current_action_key)
        if not act:
            return QPixmap(), QRectF()
        idx = (self.current_frame if frame_idx is None else int(frame_idx)) % act["count"]
        start, end = (40, 64) if getattr(self, "_desktop_running", False) else (0, act["count"])
        if self.is_single_frame_pixmap(act):
            pixmap = self._load_action_pixmap(act, idx, loop_start=start, loop_end=end)
            self._current_pixmap = pixmap
            return pixmap, QRectF(0, 0, pixmap.width(), pixmap.height())
        if self._current_pixmap.isNull() or self._current_pixmap.width() <= act["frame_w"]:
            self._current_pixmap = self._sheet_cache.get(act["path"])
        col = idx % act["columns"]
        row = idx // act["columns"]
        return self._current_pixmap, QRectF(
            col * act["frame_w"], row * act["frame_h"], act["frame_w"], act["frame_h"]
        )

    def set_low_memory_mode(self, enabled: bool):
        enabled = bool(enabled)
        if self.low_memory_mode == enabled:
            return
        self.low_memory_mode = enabled
        if enabled:
            self._sheet_cache._sheets.clear()
        else:
            self._frame_reader.clear()
        act = self.actions.get(self.current_action_key)
        if act:
            try:
                self._current_pixmap = self._load_action_pixmap(act, self.current_frame % act["count"])
            except ValueError:
                pass
        self.update()

    def _apply_size(self):
        act = self.actions.get(self.current_action_key)
        if act:
            w = int(act["frame_w"] * self.scale_factor)
            h = int(act["frame_h"] * self.scale_factor)
            self.resize(w + 30, h + 30)
        else:
            self.resize(240, 240)

    def _restore_visible_position(self):
        """仅启动恢复时纠正旧屏外坐标；运行中不约束用户放置。"""
        screens = QApplication.screens()
        if not screens:
            return
        center = self.geometry().center()
        screen = QApplication.screenAt(center)
        if screen is None:
            def distance(candidate):
                rect = candidate.availableGeometry()
                dx = max(rect.left() - center.x(), 0, center.x() - rect.right())
                dy = max(rect.top() - center.y(), 0, center.y() - rect.bottom())
                return dx * dx + dy * dy
            screen = min(screens, key=distance)
        geom = screen.availableGeometry()
        x = max(geom.left(), min(self.x(), geom.right() - self.width() + 1))
        y = max(geom.top(), min(self.y(), geom.bottom() - self.height() + 1))
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)

    def _place_at_bottom_right(self):
        screen = self.screen() or QApplication.primaryScreen()
        geom = screen.availableGeometry() if screen else None
        saved_x = self.config_mgr.get("pet_pos_x", None)
        saved_y = self.config_mgr.get("pet_pos_y", None)

        if saved_x is not None and saved_y is not None and geom:
            try:
                sx, sy = int(saved_x), int(saved_y)
                self.move(sx, sy)
                self._restore_visible_position()
                return
            except (ValueError, TypeError):
                pass

        if geom:
            x = geom.x() + geom.width() - self.width() - 80
            y = geom.y() + geom.height() - self.height() - 110
        else:
            x, y = 1400, 700
        self.move(x, y)
        self._restore_visible_position()

    def set_action(self, key: str, *, restart=False):
        local = getattr(self, 'hakimi_local', None)
        if local is not None and (local.fx.active or local.playing_effects()):
            local.cancel('action-changed')
        if getattr(self, '_desktop_running', False):
            return False
        if self._thinking_active and key != 'thinking' and not self._starting_desktop_move:
            return False
        if key not in self.actions:
            return False
        if self.current_action_key != key or restart:
            try:
                act = self.actions[key]
                start_frame = 40 if getattr(self, "_starting_desktop_move", False) and key == "gemini:原地左转奔跑" else 0
                pixmap = self._load_action_pixmap(act, start_frame)
            except ValueError as exc:
                self.show_critique(str(exc))
                return False
            self._current_pixmap = pixmap
            self.current_action_key = key
            self.current_frame = 0
            self.frame_accumulator = 0.0
            self._apply_size()
            self.update()
        self._loop_override = None
        self._next_random_at = time.monotonic() + self.random_action_interval
        return True

    def play_action(self, key: str, *, loop=False):
        if not self.set_action(key, restart=True):
            return False
        self._loop_override = (True if self._thinking_active and key == 'thinking'
                               else None if key == "idle" and loop else bool(loop))
        return True

    def configure_random_playback(self, enabled, interval):
        self.random_actions_enabled = bool(enabled)
        try:
            self.random_action_interval = max(5, min(3600, int(interval)))
        except (ValueError, TypeError):
            self.random_action_interval = 5
        self._next_random_at = time.monotonic() + self.random_action_interval

    def begin_desktop_move(self, dx):
        """模型驱动移动时临时占用动作；素材原始朝向为左。"""
        facing = self._body_transform().m11() < 0
        self._starting_desktop_move = True
        try:
            if self.play_action('gemini:原地左转奔跑', loop=True):
                self._desktop_running = True
                self._desktop_run_flipped = dx > 0 if dx else facing
                self.current_frame = 40
                self.update()
        finally:
            self._starting_desktop_move = False

    def end_desktop_move(self):
        if not getattr(self, '_desktop_running', False):
            return
        self._desktop_running = False
        self._desktop_run_flipped = None
        self.set_action('thinking' if self._thinking_active else 'idle', restart=True)

    def _maybe_play_random(self):
        local = getattr(self, 'hakimi_local', None)
        if local is not None and local.fx.active:
            return
        if (not self.random_actions_enabled or not self.isVisible() or self.is_dragging
                or getattr(self, "feature_motion_active", False) or getattr(self, "feature_sleeping", False)
                or self._thinking_active or self._menu_open
                or self.interaction_dialog.isVisible() or self.current_action_key != "idle"
                or self._loop_override is not None or time.monotonic() < self._next_random_at):
            return
        thinking_path = self.actions.get('thinking', {}).get('path')
        choices = [key for key, row in self.actions.items()
                   if key not in ('idle', 'thinking', self._last_random_key)
                   and row.get('id') != LEGACY_ACTIONS['thinking']['file']
                   and (thinking_path is None or row.get('path') != thinking_path)]
        if choices:
            key = random.choice(choices)
            if self.play_action(key):
                self._last_random_key = key
        self._next_random_at = time.monotonic() + self.random_action_interval

    def set_request_thinking(self, active: bool):
        """请求持有思考状态；启动问候等普通回复不能提前解除。"""
        local = getattr(self, 'hakimi_local', None)
        if active and local is not None:
            local.cancel('model-request')
        self._request_thinking_active = bool(active)
        self.set_thinking(active)

    def set_thinking(self, is_thinking: bool):
        previous = self._thinking_active
        self._thinking_active = bool(is_thinking or self._request_thinking_active)
        if self._thinking_active:
            self.set_action("thinking", restart=not previous)
        else:
            if self.current_action_key == "thinking":
                self.set_action("idle")

    def set_emotion(self, emotion: str):
        em = emotion.lower()
        if em == "shocked":
            self.set_action("shocked")
        elif em == "curious":
            # 好奇是回复表情，只播一次；真正请求仍由_thinking_active强制循环。
            self.play_action("thinking", loop=False)
        elif em in ["confident", "relieved"]:
            self.trigger_happy_reaction()
        else:
            self.set_action("idle")

    def cycle_next_outfit(self):
        keys = list(self.actions)
        if not keys:
            return
        try:
            curr_idx = keys.index(self.current_action_key)
            next_idx = (curr_idx + 1) % len(keys)
        except ValueError:
            next_idx = 0
        target = keys[next_idx]
        if not self.set_action(target):
            return
        title = self.actions[target]["title"]
        self.show_critique(f"已切换动作：【{title}】喵~")

    def update_size(self, new_height: int):
        act = self.actions.get(self.current_action_key)
        base_h = float(act["frame_h"]) if act and act.get("frame_h") else 360.0
        self.scale_factor = max(0.30, min(2.30, float(new_height) / base_h))
        self._apply_size()
        self.update()

    def set_accessory(self, acc_id: str):
        if isinstance(acc_id, dict):
            from hakimi_economy import SLOTS
            acc = {slot: key if SLOTS.get(key) == slot else 'none'
                   for slot, key in acc_id.items() if slot in ('head', 'face', 'back')}
        else:
            acc = acc_id if acc_id in ACCESSORY_NAMES else "none"
        if self.equipped_accessory != acc:
            self.equipped_accessory = acc
            self.update()

    def set_wand_mode(self, enabled: bool):
        self.wand_mode = bool(enabled)

    def apply_buff(self, kind: str, duration_sec: float):
        self._buff_kind = kind
        self._buff_until = time.monotonic() + max(0.0, float(duration_sec))
        self.update()

    def spawn_particles(self, count: int = 8, chars=None, colors=None):
        cx = self.width() / 2.0
        cy = self.height() / 3.0
        limit = min(count, max(0, 22 - len(self.particles)))
        for _ in range(limit):
            p = FloatingParticle(cx, cy)
            if chars:
                p.char = random.choice(chars)
            if colors:
                p.color = QColor(random.choice(colors))
            self.particles.append(p)
        self.update()

    def set_dynamic_fps(self, fps: int):
        self.dynamic_fps = max(6, min(36, int(fps)))
        self.playback_speed_multiplier = self.dynamic_fps / 12.0

    def trigger_happy_reaction(self, x=None, y=None):
        now = time.monotonic()
        if now - self._last_happy_feedback_at < 0.8:
            return
        self._last_happy_feedback_at = now
        if x is None:
            x = self.width() / 2.0
        if y is None:
            y = self.height() / 3.0
        # 低帧率时粒子可能尚未消散，限制总量避免连续反馈堆积。
        for _ in range(min(7, max(0, 14 - len(self.particles)))):
            self.particles.append(FloatingParticle(x, y))
        self.set_action("happy")

    def _calc_bubble_pos(self, bw: int, bh: int) -> tuple[int, int]:
        """附属浮窗统一避让，气泡始终以人物中心为首选锚点。"""
        local = getattr(self, 'hakimi_local', None)
        if local is not None:
            point = local.controls.bubble_position(bw, bh)
            return point.x(), point.y()
        from ui.pet_artwork import PetArtwork
        from ui.pet_layout import bubble_position
        from PyQt6.QtCore import QSize
        screen = self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else self.geometry().adjusted(-1000, -1000, 1000, 1000)
        point = bubble_position(PetArtwork(self).body_rect().translated(self.pos()), area, QSize(bw, bh))
        return point.x(), point.y()

    def show_critique(self, text: str, tone=''):
        self.last_critique_text = text
        self.raise_()
        self.bubble.set_tone(tone)
        bw, bh = self.bubble.calculate_size(text)
        bx, by = self._calc_bubble_pos(bw, bh)

        self.bubble.move(bx, by)
        self.bubble.show_text(text, tone=tone)
        self.bubble.raise_()

    def reopen_last_bubble(self):
        last_text = getattr(self, "last_critique_text", "") or self.bubble._full_text
        if not last_text or not last_text.strip():
            self.show_critique("刚才还没有锐评记录喵~ 点击我或按 Ctrl+F9 呼叫锐评吧！")
            return
        self.bubble.hide()
        self.interaction_dialog.open_for_critique(last_text, self.pos())

    def _step_60fps(self):
        self._maybe_play_random()
        now = time.perf_counter()
        dt = min(0.05, now - self.last_update_time)
        self.last_update_time = now
        self.time_counter += dt

        act = self.actions.get(self.current_action_key)
        mono_now = time.monotonic()
        if self._buff_kind and mono_now >= self._buff_until:
            self._buff_kind = ""
            self._float_offset_y = 0.0
        speed_boost = 1.45 if self._buff_kind == "zoomie" else 1.0
        if self._buff_kind == "float":
            self._float_offset_y = math.sin(self.time_counter * 3.2) * 10.0 - 8.0
        else:
            self._float_offset_y *= 0.85

        if act:
            target_fps = act["base_fps"] * self.playback_speed_multiplier * speed_boost
            frame_duration = 1.0 / max(1.0, target_fps)
            self.frame_accumulator += dt
            start, end = (40, 64) if getattr(self, '_desktop_running', False) else (0, act['count'])

            while self.frame_accumulator >= frame_duration:
                self.frame_accumulator -= frame_duration
                self.current_frame += 1
                if self.current_frame >= end:
                    looping = self._loop_override if self._loop_override is not None else act["loop"]
                    if looping:
                        self.current_frame = start
                    else:
                        self.set_action("idle", restart=True)
                        return

        # 60 FPS Physics (Breathing & Swing)
        if not self.is_dragging:
            breath = math.sin(self.time_counter * 3.5) * 0.018
            self.scale_y_ease = 1.0 + breath
            self.scale_x_ease = 1.0 - breath * 0.6
            self.target_tilt = math.sin(self.time_counter * 1.8) * 1.2
        else:
            self.scale_y_ease = 1.06
            self.scale_x_ease = 0.94
            self.target_tilt = max(-22.0, min(22.0, -self.velocity_x * 0.8))

        self.tilt_angle += (self.target_tilt - self.tilt_angle) * 0.22

        if self.particles:
            self.particles = [p for p in self.particles if p.update()]

        # 自适应帧率：拖拽/粒子/特效/高帧动作保持60FPS，日常呼吸30FPS，停靠静态/隐藏低频省电。
        local = getattr(self, 'hakimi_local', None)
        perched = bool(local is not None and local.theme.perch_view.active)
        visible = self.isVisible()
        active_fx = bool(
            self.is_dragging
            or self.particles
            or self._buff_kind
            or getattr(self, 'wand_mode', False)
            or getattr(self, '_desktop_running', False)
            or getattr(self, 'feature_motion_input', False)
            or abs(self._float_offset_y) > 0.2
            or (self.current_action_key != 'idle' and act and act.get('base_fps', 0) > 20)
        )
        if not visible:
            target_interval = 250
        elif perched and not active_fx:
            target_interval = 120
        elif active_fx:
            target_interval = 16
        else:
            target_interval = 33
        if self.physics_timer.interval() != target_interval:
            self.physics_timer.setInterval(target_interval)

        if visible and not (perched and not active_fx):
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._press_moved = False
            self.is_dragging = True
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.last_global_pos = event.globalPosition().toPoint()
            self.velocity_x = 0.0
            event.accept()
        elif event.button() == Qt.MouseButton.MiddleButton:
            self._click_count = 0
            self.cycle_next_outfit()
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton:
            self._click_count = 0
            self._show_context_menu(event.globalPosition().toPoint())
            event.accept()

    def mouseMoveEvent(self, event):
        if self.is_dragging:
            curr_pos = event.globalPosition().toPoint()
            if self._press_global is not None and (curr_pos - self._press_global).manhattanLength() >= QApplication.startDragDistance():
                self._press_moved = True
                self._click_count = 0
                if self.current_action_key != "dangling" and not getattr(self, "feature_motion_input", False):
                    self.set_action("dangling")
            if not self._press_moved:
                event.accept()
                return
            self.velocity_x = (curr_pos.x() - self.last_global_pos.x())
            self.last_global_pos = curr_pos
            self.move(curr_pos - self._drag_pos)

            # Move bubble alongside in real time
            if self.bubble.isVisible():
                bx, by = self._calc_bubble_pos(self.bubble.width(), self.bubble.height())
                self.bubble.move(bx, by)
            if hasattr(self, 'interaction_dialog') and self.interaction_dialog.isVisible():
                dw = self.interaction_dialog.width()
                dh = self.interaction_dialog.height()
                self.interaction_dialog.move(self.x() - dw + 45, self.y() - dh - 10)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            is_click = self._press_global is not None and not self._press_moved
            if self._press_global is not None:
                is_click = is_click and (event.globalPosition().toPoint() - self._press_global).manhattanLength() < QApplication.startDragDistance()
            self._press_global = None
            self.is_dragging = False
            self.velocity_x = 0.0
            if (not getattr(self, "feature_motion_input", False)
                    and (self._press_moved or self.current_action_key == "dangling" or self._thinking_active)):
                self.set_action("thinking" if self._thinking_active else "idle")
            self._next_random_at = time.monotonic() + self.random_action_interval
            # Save pet desktop coordinates on drag end
            self.config_mgr.save({
                "pet_pos_x": self.x(),
                "pet_pos_y": self.y()
            })
            if is_click and not getattr(self, 'feature_hakimi_gestures', False):
                now = time.monotonic()
                if self._click_count == 0 or now - self._click_started_at > 2.0:
                    self._click_count = 0
                    self._click_started_at = now
                self._click_count += 1
                if self._click_count == 5:
                    self._click_count = 0
                    self.request_critique.emit()
                elif (not self._thinking_active and not getattr(self, "feature_sleeping", False)
                      and not getattr(self, 'feature_hakimi_gestures', False)):
                    rel_y = event.position().y() / max(1.0, float(self.height()))
                    if rel_y < 0.36:
                        self.spawn_particles(4, chars=["♥", "✨"], colors=["#f9a8d4", "#fde68a"])
                        key = random.choice(["happy", "gemini:点击回应-元气挥手"])
                        self.play_action(key if key in self.actions else "happy", loop=False)
                    elif rel_y < 0.68:
                        self.spawn_particles(4, chars=["🌸", "✨"], colors=["#f5a6d8", "#93c5fd"])
                        key = "gemini:点击回应-害羞惊讶"
                        self.play_action(key if key in self.actions else "happy", loop=False)
                    else:
                        if now - self._tail_poke_at > 4.0:
                            self._tail_poke_count = 0
                        self._tail_poke_at = now
                        self._tail_poke_count += 1
                        key = random.choice(["gemini:点击回应-傲娇生气", "gemini:用蓬松紫色猫尾拍打地面"])
                        self.play_action(key if key in self.actions else "shocked", loop=False)
                        if self._tail_poke_count >= 3:
                            self._tail_poke_count = 0
                            self.spawn_particles(8, chars=["⚡", "💢", "✨"], colors=["#fda4af", "#fde68a"])
                            self.show_critique("呀！！连续偷袭猫尾三次，毛绒防卫警报启动🚨")
            else:
                self._click_count = 0
            event.accept()
            self.interaction_released.emit()

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mouseDoubleClickEvent(event)
        # Qt第二下发送双击事件而非普通按下，仍须配对本次释放计一次点击。
        self.mousePressEvent(event)
        if not getattr(self, 'feature_hakimi_gestures', False):
            self.trigger_happy_reaction(event.position().x(), event.position().y())
        event.accept()

    def wheelEvent(self, event):
        # 滚轮仅交给滚动容器，不切换动作；中键和原菜单仍可显式切换。
        event.ignore()

    def _build_context_menu(self):
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #2b2b36;
                color: #e0e0e0;
                border: 1px solid #4a4a5a;
                border-radius: 8px;
                padding: 4px;
                font-family: 'PingFang SC', 'Microsoft YaHei', sans-serif;
                font-size: 13px;
            }
            QMenu::item {
                padding: 6px 20px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: #ff4e88;
                color: #ffffff;
            }
            QMenu::separator {
                height: 1px;
                background-color: #4a4a5a;
                margin: 4px 8px;
            }
        """)

        critique_act = QAction("💬 呼叫锐评 (Ctrl+F9)", self)
        critique_act.triggered.connect(self.request_critique.emit)
        menu.addAction(critique_act)

        act_reopen = QAction("💬 打开刚才的评论框/吐槽互动", self)
        act_reopen.triggered.connect(self.reopen_last_bubble)
        menu.addAction(act_reopen)

        switch_act = QAction("🎭 切换动作/神态", self)
        switch_act.triggered.connect(self.cycle_next_outfit)
        menu.addAction(switch_act)

        library = menu.addMenu(f"🎬 全部动作（{len(self.actions)}）")
        groups = {}
        for key, row in self.actions.items():
            category = row["category"]
            if category not in groups:
                groups[category] = library.addMenu(category)
            choice = groups[category].addAction(row["title"])
            choice.setData(key)
            choice.setCheckable(True)
            choice.setChecked(key == self.current_action_key)
            choice.triggered.connect(lambda _checked=False, selected=key: self.play_action(selected))

        menu.addSeparator()

        settings_act = QAction("⚙️ 设置中心", self)
        settings_act.triggered.connect(self.open_settings.emit)
        menu.addAction(settings_act)

        tts_act = QAction("🔊 切换语音开关", self)
        tts_act.triggered.connect(self.toggle_tts.emit)
        menu.addAction(tts_act)

        auto_act = QAction("👁️ 自动感知开关", self)
        auto_act.triggered.connect(self.toggle_auto.emit)
        menu.addAction(auto_act)

        menu.addSeparator()

        quit_act = QAction("❌ 退出程序", self)
        quit_act.triggered.connect(self.quit_app.emit)
        menu.addAction(quit_act)

        return menu

    def _show_context_menu(self, global_pos: QPoint):
        menu = self._build_context_menu()
        self._menu_open = True
        try:
            menu.exec(global_pos)
        finally:
            self._menu_open = False
            self._next_random_at = time.monotonic() + self.random_action_interval
            menu.deleteLater()

    def _body_transform(self):
        cx = self.width() / 2.0
        cy = self.height() - 15.0

        transform = QTransform()
        transform.translate(getattr(self, 'play_offset_x', 0.), getattr(self, 'play_offset_y', 0.))
        if abs(self._float_offset_y) > 0.2:
            transform.translate(0.0, self._float_offset_y)
        transform.translate(cx, cy)
        transform.rotate(self.tilt_angle + getattr(self, 'play_tilt', 0.))
        squash = max(0., min(.18, getattr(self, "feature_squash", 0.)))
        transform.scale(self.scale_x_ease * (1 + squash) * getattr(self, 'play_scale_x', 1.),
                        self.scale_y_ease * (1 - squash) * getattr(self, 'play_scale_y', 1.))
        transform.translate(-cx, -cy)
        flipped = getattr(self, '_desktop_run_flipped', None)
        if flipped is None:
            flipped = bool(getattr(self, 'feature_flipped', False)) ^ bool(getattr(self, 'manual_mirrored', False))
        if flipped:
            transform.translate(self.width(), 0)
            transform.scale(-1, 1)
        return transform

    def paintEvent(self, event):
        act = self.actions.get(self.current_action_key)
        if not act:
            return

        custom_resource = getattr(self, "feature_resource_pixmap", None)
        if custom_resource is not None and not custom_resource.isNull():
            frame_pixmap, src_rect = custom_resource, QRectF(custom_resource.rect())
        else:
            try:
                frame_pixmap, src_rect = self.current_frame_pixmap_and_source(self.current_frame)
            except ValueError:
                return
        if frame_pixmap.isNull():
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        local = getattr(self, 'hakimi_local', None)
        if local is not None:
            local.controls.play.paint_background(painter)
        painter.setTransform(self._body_transform())

        dst_w = int(act["frame_w"] * self.scale_factor)
        dst_h = int(act["frame_h"] * self.scale_factor)
        dst_rect = QRect(15, 15, dst_w, dst_h)
        draw_accessory_behind(painter, QRectF(dst_rect), self.equipped_accessory, self.time_counter)
        painter.drawPixmap(QRectF(dst_rect), frame_pixmap, src_rect)
        draw_accessory_front(painter, QRectF(dst_rect), self.equipped_accessory, self.time_counter)

        painter.resetTransform()

        for p in self.particles:
            color = QColor(p.color)
            color.setAlpha(max(0, min(255, int(p.alpha))))
            font = QFont("Segoe UI Emoji", int(p.size))
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(int(p.x), int(p.y), p.char)
