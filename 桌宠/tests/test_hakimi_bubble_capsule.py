"""玻璃聊天气泡：双版原字号、全文自适应和离屏穿透回归。"""
import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import QApplication, QPushButton

from hakimi_glass import GlassWindow, clip_shape
from hakimi_style import ThemePainter
from ui.bubble_widget import SpeechBubble
from ui.dynamic_bubble_widget import DynamicSpeechBubble


@pytest.fixture(params=[SpeechBubble, DynamicSpeechBubble])
def bubble(request):
    app = QApplication.instance() or QApplication([])
    widget = request.param()
    yield app, widget
    widget.hide_bubble()
    widget.close()


def test_message_has_no_header_close_or_mouse_target(bubble):
    app, widget = bubble
    assert widget.property('hakimi_capsule') is True
    assert not hasattr(widget, 'title_label')
    assert not widget.findChildren(QPushButton)
    assert widget.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert widget.windowFlags() & Qt.WindowType.WindowTransparentForInput
    widget.show_text('紧凑提示')
    app.processEvents()
    assert widget.windowHandle().flags() & Qt.WindowType.WindowTransparentForInput
    assert widget.label.font().pointSize() == (10 if isinstance(widget, SpeechBubble) else 9)
    assert widget.height() <= 66


def test_capsule_expands_visible_lines_without_discarding_full_reply(bubble):
    _, widget = bubble
    text = '完整回复不能被胶囊截断后丢失。' * 90
    widget.show_text(text)
    widget.type_timer.stop()
    for _ in range(len(text) + 1):
        widget._type_next_char()
    assert widget._full_text == text
    assert widget.label.text() == text
    assert len(widget.label.display_lines()) > 2
    assert not widget.label.display_lines()[-1].endswith('…')
    assert widget.width() <= widget.max_width
    assert widget.calculate_size(text * 2)[1] > widget.calculate_size(text)[1]


def test_direct_stream_label_updates_keep_all_lines_and_valid_geometry(bubble):
    app, widget = bubble
    text = '流式追加的完整内容。' * 90
    widget.type_timer.stop()
    widget._full_text = text
    widget._current_index = len(text)
    width, height = widget.calculate_size(text)
    # 兼容现有LivePetView的旧padding写法，不能破坏新布局。
    widget.label.setFixedWidth(width - 56)
    widget.setFixedSize(width, height)
    widget.label.setText(text)
    widget.show()
    app.processEvents()
    assert widget._full_text == text
    assert len(widget.label.display_lines()) > 2
    assert widget.label.geometry().right() < widget.card.geometry().right()
    assert not widget.type_timer.isActive()


def test_tones_follow_reference_palette_and_reset_for_normal_message(bubble):
    _, widget = bubble
    for tone, color in [('work', '#93c5fd'), ('success', '#6ee7b7'),
                        ('error', '#fda4af'), ('egg', '#fde68a')]:
        widget.show_text('提示', tone=tone)
        assert widget.tone == tone
        assert widget.tone_color.name() == color
    widget.show_text('普通回复')
    assert widget.tone == ''
    assert widget.tone_color is None


def test_theme_switch_does_not_restore_old_card_tail_or_lose_reply(bubble):
    app, widget = bubble
    widget.show_text('保留这条完整回复', tone='egg')
    painter = ThemePainter()
    for preset in ('velvet', 'aurora', 'original', 'crystal'):
        painter.apply(widget, preset, 70)
        app.processEvents()
        assert widget.preset == preset
        assert widget.tone == 'egg'
        assert widget._full_text == '保留这条完整回复'
        assert widget.property('glass_radius') == 12
        assert widget.windowFlags() & Qt.WindowType.WindowTransparentForInput
        assert 'BubbleCard' not in widget.styleSheet()


def test_native_clip_matches_message_tail_and_keeps_alpha(bubble):
    app, widget = bubble
    widget.show_text('紧凑的聊天消息')
    glass = GlassWindow(widget)
    glass.set_enabled(True)
    app.processEvents()
    card = widget.card.geometry()
    shape = clip_shape(widget)
    assert shape.contains(card.center())
    assert shape.contains(QPoint(card.right() - 24, card.bottom() + 4))
    assert not shape.contains(card.topLeft())
    assert widget.mask().isEmpty()
    assert not glass.native_active
    assert widget.property('glass_tail_color') is None


def test_typewriter_hide_and_signal_contract_remain_unchanged(bubble):
    _, widget = bubble
    closed = []
    widget.closed.connect(lambda: closed.append(True))
    widget.show_text('你好', duration_ms=12345)
    assert widget.hide_timer.interval() == 12345
    widget.type_timer.stop()
    widget._type_next_char()
    assert widget.label.text() == '你'
    widget._type_next_char()
    widget._type_next_char()
    assert widget.label.text() == '你好'
    widget.hide_bubble()
    assert closed == [True]
    assert widget._full_text == '你好'
    assert not widget.type_timer.isActive()
    assert not widget.hide_timer.isActive()
    assert not widget.isVisible()


def test_compact_message_wraps_and_keeps_tone_dot(bubble, tmp_path):
    app, widget = bubble
    widget.show_text('今日成功锐评额度已用完，可修改上限或明日继续', tone='success')
    widget.type_timer.stop()
    widget.label.setText(widget._full_text)
    app.processEvents()
    image = widget.grab().toImage()
    card = widget.card.geometry()
    y = card.center().y()
    assert image.pixelColor(0, 0).alpha() == 0
    assert widget.width() <= 280
    assert len(widget.label.display_lines()) >= 2
    assert image.pixelColor(card.right() - 24, card.bottom() + 4).alpha() > 100
    dot = image.pixelColor(card.left() + 14, y)
    assert dot.green() > 220 and dot.red() < 140
    assert image.save(str(tmp_path / 'capsule.png'))


def test_explicit_lines_and_emoji_stay_compact_without_losing_source(bubble):
    _, widget = bubble
    text = '🐱 第一行\n⭐ 第二行\n第三行完整展开'
    widget.show_text(text)
    widget.type_timer.stop()
    widget.label.setText(text)
    assert widget.label.display_lines() == ['🐱 第一行', '⭐ 第二行', '第三行完整展开']
    assert widget._full_text == text
    widget.set_max_width(180)
    assert widget.calculate_size('🐱' * 300)[0] == 180


def test_tail_flips_toward_pet_without_reflow_or_text_change(bubble):
    app, widget = bubble
    widget.move(300, 300)
    widget.show_text('小七在这里回复你。')
    original = widget.size()
    card = widget.card.geometry()
    for above in (True, False):
        widget.set_tail_target(QPoint(widget.x() + 24, widget.y() + (-100 if above else 300)))
        app.processEvents()
        shape = clip_shape(widget)
        y = card.top() - 4 if above else card.bottom() + 4
        assert shape.contains(QPoint(card.left() + 24, y))
        assert widget.size() == original
        assert widget._full_text == '小七在这里回复你。'


def test_typewriter_first_line_stays_at_top_while_more_lines_arrive(bubble):
    app, widget = bubble
    text = '余额查询 · 云服务器转发Gemini官方\n每日请求额度（中转估算）\n当前模型已用48次\n剩余452次\n最后一行。'
    widget.show_text(text)
    widget.type_timer.stop()
    size = widget.size()
    first_rows = []
    for prefix in ('余额查询', text):
        widget.label.setText(prefix)
        app.processEvents()
        image = widget.label.grab().toImage()
        # 只比较两阶段共有的前四个字，避免后续不同字形的笔画顶部相差1px。
        prefix_width = widget.label.fontMetrics().horizontalAdvance('余额查询')
        rows = [y for y in range(image.height()) for x in range(prefix_width)
                if (color := image.pixelColor(x, y)).red() > 220
                and color.green() > 220 and color.blue() > 220]
        assert rows
        first_rows.append(min(rows))
        assert widget.size() == size
    assert first_rows[0] == first_rows[1]
    assert first_rows[0] < widget.label.fontMetrics().lineSpacing()
