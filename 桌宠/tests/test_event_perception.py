"""新版事件感知的注入式离线验证，不读取真实桌面。"""
import event_perception
from event_perception import EventPerception


def win(title='任务甲', hwnd=1, **extra):
    return dict(hwnd=hwnd, process='code.exe', title=title, scene='work', **extra)


def detector():
    return EventPerception(window_identity=lambda hwnd: (True, 123))


def test_first_observation_and_time_do_not_create_event():
    p = detector()
    assert p.observe(win(), 10)['event_id'] is None
    result = p.observe(win(), 1000)
    assert result['event_id'] is None
    assert result['window_observed_seconds'] == 990


def test_new_task_is_immediate_and_each_return_has_a_new_episode():
    p = detector()
    p.observe(win(), 0)
    event = p.observe(win('任务乙'), 1)['event_id']
    assert event
    assert p.observe(win('任务乙'), 2)['event_id'] is None
    assert p.observe(win(), 3)['event_id']
    assert p.observe(win(), 4)['event_id'] is None
    assert p.observe(win('任务乙'), 5)['event_id'] != event
    assert p.observe(win('任务乙'), 6)['event_id'] is None


def test_noise_is_not_new_task():
    p = detector()
    p.observe(win('文档 12:30 10%'), 0)
    assert p.observe(win('*文档 12:31 20%'), 1)['event_id'] is None
    assert p.observe(win('文档 12:32 30%'), 2)['event_id'] is None


def test_self_preserves_context_without_switch():
    p = detector()
    p.observe(win(), 0)
    result = p.observe({'is_self': True, 'hwnd': 2, 'process': 'pet.exe', 'title': '桌宠'}, 5)
    assert result['title'] == '任务甲'
    assert result['event_id'] is None
    assert result['foreground_seconds'] == 5


def test_handle_reuse_and_invalid_window_reset_duration():
    identity = [True, 1]
    p = EventPerception(window_identity=lambda hwnd: tuple(identity))
    p.observe(win(), 0)
    identity[1] = 2
    assert p.observe(win(), 10)['window_observed_seconds'] == 0
    identity[0] = False
    assert p.observe(win(), 20)['window_observed_seconds'] is None


def test_idle_is_conservative():
    p = detector()
    assert p.observe(win(), 0)['idle_known'] is False
    assert p.observe(win(), 1, idle_seconds=301)['is_idle'] is True
    assert p.observe(win(), 2, idle_seconds=301, media={'playing': True})['is_idle'] is False
    assert p.observe(win(), 3, idle_seconds=301, gamepad_active=True)['is_idle'] is False
    assert p.observe(win(scene_override=True) | {'scene': 'text'}, 4, idle_seconds=301)['is_idle'] is False


def test_title_result_is_boundary_and_media_content_changes():
    p = detector()
    p.observe(win(), 0, media={'content_id': 'one', 'playing': True})
    result = p.observe(win('任务甲 测试失败'), 1)
    assert result['event_level'] == 'strong'
    assert p.observe(win('任务甲 测试失败'), 3, media={'content_id': 'two', 'playing': True})['event_level'] == 'boundary'
    assert p.observe(win('任务甲 测试失败'), 4, media={'content_id': 'two', 'playing': True})['event_id'] is None


def test_recent_programs_are_bounded_short_and_related():
    p = detector()
    for n in range(9):
        p.observe(win('长' * 140 + str(n), hwnd=n+1) | {'process': f'app{n}.exe'}, n)
    programs = p.observe(win(), 20)['foreground_programs']
    assert len(programs) <= 5
    assert all(len(item['title']) <= 100 for item in programs)


def test_actual_browser_office_and_ai_titles_select_their_scene_switches():
    p = detector()
    assert p.observe(win() | {'process': 'msedge.exe', 'scene': 'general'}, 1)['scene'] == 'browser'
    assert p.observe(win() | {'process': 'winword.exe', 'scene': 'general'}, 2)['scene'] == 'text'
    assert p.observe(win('ChatGPT - 新对话') | {'process': 'msedge.exe', 'scene': 'general'}, 3)['scene'] == 'ai'


def test_recent_related_foreground_programs_include_editor_and_terminal():
    p = detector()
    p.observe(win('项目编辑器'), 0)
    result = p.observe(win('项目测试结果', hwnd=2) | {'process': 'windowsterminal.exe'}, 1)
    assert {item['process'] for item in result['foreground_programs']} == {'code.exe', 'windowsterminal.exe'}


def test_pause_resume_does_not_create_events_but_ended_does():
    p = detector()
    p.observe(win(), 0, media={'content_id': 'a', 'playing': True})
    for n, playing in enumerate([False, False, True, True], 1):
        assert p.observe(win(), n, media={'content_id': 'a', 'playing': playing})['event_id'] is None
    assert p.observe(win(), 5, media={'content_id': 'a', 'ended': True})['event_level'] == 'boundary'
    assert p.observe(win(), 6, media={'content_id': 'a', 'ended': True})['event_id'] is None


def test_unknown_idle_and_missing_window_are_not_confirmed():
    p = detector()
    for idle in [None, float('nan'), float('inf'), -1, True]:
        result = p.observe(win(), 1, idle_seconds=idle)
        assert not result['idle_known'] and not result['is_idle']
    result = p.observe({'title': '', 'scene': 'unsupported'}, 2)
    assert result['scene'] == 'general'
    assert result['window_observed_seconds'] is None


def test_title_changes_are_immediate_but_self_movement_is_not_evidence():
    p = detector()
    p.observe(win(), 0)
    assert p.observe(win('过渡标题'), 1)['event_id']
    assert p.observe(win(), 2)['event_id']
    for n in range(3, 7):
        assert p.observe(win() | {'rect': {'left': n}}, n)['event_id'] is None


def test_distinct_numbered_file_names_are_content_evidence():
    p = detector()
    p.observe(win('module1.py - Code'), 0)
    assert p.observe(win('module2.py - Code'), 1)['event_id']
    assert p.observe(win('module2.py - Code'), 2)['event_id'] is None


def test_xinput_connection_is_not_activity_but_packet_or_stick_is(monkeypatch):
    values = {'packet': 1, 'left_x': 0}

    class GetState:
        def __call__(self, index, pointer):
            if index:
                return 1167
            pointer._obj.packet = values['packet']
            pointer._obj.gamepad.left_x = values['left_x']
            return 0

    class Library:
        XInputGetState = GetState()

    monkeypatch.setattr(event_perception.ctypes, 'WinDLL', lambda name: Library())
    event_perception._XINPUT_PACKETS.clear()
    assert not event_perception._sample_gamepad()
    assert not event_perception._sample_gamepad()
    values['packet'] = 2
    assert event_perception._sample_gamepad()
    assert not event_perception._sample_gamepad()
    values['left_x'] = 10000
    assert event_perception._sample_gamepad()
