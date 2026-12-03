"""同窗活动和长期安静候选，纯本地、不调用模型。"""
from event_config import defaults


def info(**extra):
    return dict(title='同一文档', process='editor.exe', scene='work',
                desktop_available=True, **extra)


def test_same_window_input_batches_make_new_candidates_without_time_wait():
    from event_activity import EventActivity
    p = EventActivity(uniform=lambda low, high: low)
    cfg = defaults() | {'activity_samples': 3}
    assert p.observe(info(input_changed=True), 0, cfg) is None
    assert p.observe(info(input_changed=True), .1, cfg) is None
    first = p.observe(info(input_changed=True), .2, cfg)
    assert first['source'] == 'activity'
    assert p.observe(info(), .3, cfg) is None
    for n in range(2):
        assert p.observe(info(input_changed=True), 1+n, cfg) is None
    assert p.observe(info(input_changed=True), 3, cfg)['source'] == 'activity'


def test_quiet_evaluation_once_per_random_interval_and_not_confirmed_idle():
    from event_activity import EventActivity
    p = EventActivity(uniform=lambda low, high: low)
    cfg = defaults() | {'quiet_min_minutes': 1, 'quiet_max_minutes': 1}
    assert p.observe(info(scene_override=True) | {'scene': 'text'}, 0, cfg) is None
    assert p.observe(info() | {'scene': 'text'}, 60, cfg)['source'] == 'quiet'
    assert p.observe(info() | {'scene': 'text'}, 61, cfg) is None
    assert p.observe(info(is_idle=True), 120, cfg) is None


def test_request_completion_and_disabled_modes_reset_quiet_schedule():
    from event_activity import EventActivity
    p = EventActivity(uniform=lambda low, high: low)
    cfg = defaults() | {'quiet_min_minutes': 1, 'quiet_max_minutes': 1}
    p.observe(info() | {'scene': 'text'}, 0, cfg)
    p.mark_request(59, cfg)
    assert p.observe(info() | {'scene': 'text'}, 60, cfg) is None
    assert p.observe(info() | {'scene': 'text'}, 119, cfg)
    cfg.update(activity_enabled=False, quiet_enabled=False)
    assert p.observe(info(input_changed=True), 500, cfg) is None


def test_unchanged_last_input_is_not_recounted():
    from tests.test_event_perception import detector, win
    p = detector()
    assert not p.observe(win(), 100, idle_seconds=1)['input_changed']
    assert not p.observe(win(), 102, idle_seconds=3)['input_changed']
    assert p.observe(win(), 104, idle_seconds=.1)['input_changed']


def test_window_return_creates_new_episode_without_stability_wait():
    from tests.test_event_perception import detector, win
    p = detector()
    p.observe(win('甲'), 0)
    one = p.observe(win('乙'), 1)['event_id']
    assert one
    assert p.observe(win('乙'), 2)['event_id'] is None
    assert p.observe(win('甲'), 3)['event_id']
    assert p.observe(win('乙'), 4)['event_id'] != one


def test_gesture_has_no_post_gesture_delay(tmp_path):
    from tests.test_event_policy import policy, timestamp
    p = policy(tmp_path)
    now = timestamp()
    p.record_interaction('fling', now)
    assert p.take_interaction(now)['interaction'] == 'fling'


def test_input_tick_ignores_polling_jitter_and_detects_each_new_input():
    from tests.test_event_perception import detector, win
    p = detector()
    assert not p.observe(win(), 100, idle_seconds=0, input_tick=123)['input_changed']
    assert not p.observe(win(), 104, idle_seconds=3, input_tick=123)['input_changed']
    assert p.observe(win(), 104, idle_seconds=0, input_tick=124)['input_changed']


def test_activity_rhythm_transition_is_optional_and_does_not_wait_for_seconds():
    from event_activity import EventActivity
    p = EventActivity()
    cfg = defaults() | {'activity_samples': 6}
    p.observe(info(input_changed=True, user_active=True), 0, cfg)
    p.observe(info(input_changed=True, user_active=True), .1, cfg)
    assert p.observe(info(user_active=False), .2, cfg)['source'] == 'rhythm'
    cfg['rhythm_enabled'] = False
    p.observe(info(input_changed=True, user_active=True), .3, cfg)
    p.observe(info(input_changed=True, user_active=True), .4, cfg)
    assert p.observe(info(user_active=False), .5, cfg) is None
