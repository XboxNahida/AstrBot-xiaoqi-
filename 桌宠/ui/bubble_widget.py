"""桌宠气泡，复用原版极简玻璃胶囊。"""
from ui.hakimi_bubble import HakimiBubble


class SpeechBubble(HakimiBubble):
    type_interval = 20
    font_point_size = 10
    default_max_width = 280
