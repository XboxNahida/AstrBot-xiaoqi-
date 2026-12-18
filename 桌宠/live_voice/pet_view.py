"""实时语音专用的轻量表现适配；不触碰桌宠物理和输入窗口标志。"""
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication


class LivePetView:
    def __init__(self, pet):
        self.pet = pet
        self.active = False
        self.random_before = None
        self.state = None
        self.owned_action = None
        self.dismissed = False
        bubble = getattr(pet, 'bubble', None)
        if bubble is not None:
            bubble.closed.connect(self._dismiss)

    def _dismiss(self):
        self.dismissed = True

    def begin(self):
        self.active = True
        self.state = None
        self.dismissed = False
        if hasattr(self.pet, 'random_actions_enabled'):
            self.random_before = self.pet.random_actions_enabled
            self.pet.random_actions_enabled = False

    def _moving(self):
        return any(getattr(self.pet, key, False) for key in
                   ('is_dragging', 'feature_motion_active', 'feature_sleeping', '_desktop_running'))

    def set_state(self, state):
        if self.state == state:
            return
        self.state = state
        if self._moving():
            return
        if hasattr(self.pet, 'play_action'):
            action = {'连接中': 'thinking', '思考中': 'thinking',
                      '说话中': 'happy'}.get(state, 'idle')
            if self.pet.play_action(action, loop=action == 'thinking'):
                self.owned_action = action
        elif hasattr(self.pet, 'set_emotion'):
            emotion = {'思考中': 'curious', '连接中': 'curious',
                       '说话中': 'confident'}.get(state, 'relieved')
            self.pet.set_emotion(emotion)

    def show(self, text, *, new=False):
        if new:
            self.dismissed = False
        if self.dismissed or not text:
            return
        # 完整转写留在记录面板；桌宠气泡只显示最近片段，防止长回复铺满屏幕。
        text = text if len(text) <= 350 else '…' + text[-349:]
        bubble = getattr(self.pet, 'bubble', None)
        if bubble is None:
            self.pet.show_critique(text)
            return
        # 使用原气泡布局，不触发原控制器TTS，不反复raise桌宠，也不启动打字机。
        bubble.type_timer.stop()
        bubble.hide_timer.stop()
        bubble._full_text = text
        bubble._current_index = len(text)
        width, height = bubble.calculate_size(text)
        padding = 34 if hasattr(self.pet, '_calc_bubble_pos') else 56
        bubble.label.setFixedWidth(width - padding)
        bubble.setFixedSize(width, height)
        bubble.label.setText(text)
        if hasattr(self.pet, 'last_critique_text'):
            self.pet.last_critique_text = text
        self.follow()
        bubble.show()

    def follow(self):
        bubble = getattr(self.pet, 'bubble', None)
        if bubble is None or not bubble._full_text:
            return
        if hasattr(self.pet, '_calc_bubble_pos'):
            x, y = self.pet._calc_bubble_pos(bubble.width(), bubble.height())
        else:
            x, y = self.pet.x() - bubble.width() + 45, self.pet.y() - bubble.height() - 6
            screen = self.pet.screen() or QApplication.primaryScreen()
            if screen:
                area = screen.availableGeometry()
                if y < area.top():
                    y = self.pet.y() + self.pet.height() + 6
                x = max(area.left(), min(x, area.right() - bubble.width() + 1))
                y = max(area.top(), min(y, area.bottom() - bubble.height() + 1))
        point = QPoint(x, y)
        if bubble.pos() != point:
            bubble.move(point)

    def clear(self):
        bubble = getattr(self.pet, 'bubble', None)
        if bubble is not None:
            bubble.type_timer.stop()
            bubble.hide_timer.stop()
            bubble._full_text = ''
            bubble.label.clear()
            bubble.hide()
        if hasattr(self.pet, 'last_critique_text'):
            self.pet.last_critique_text = ''
        self.dismissed = False

    def end(self):
        self.clear()
        if not self.active:
            return
        self.active = False
        if self.random_before is not None:
            self.pet.random_actions_enabled = self.random_before
        if not self._moving():
            if hasattr(self.pet, 'play_action'):
                if getattr(self.pet, 'current_action_key', None) == self.owned_action:
                    self.pet.set_action('idle')
            elif hasattr(self.pet, 'set_emotion'):
                self.pet.set_emotion('relieved')
        self.owned_action = None
        self.state = None
