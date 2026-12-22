"""成功额度、挂机、互动批次与动态概率的可重放验收。"""
import copy
import datetime as dt

import pytest

from smart_config import SmartSettingsStore


def timestamp(hour=16, day=21):
    return dt.datetime(2026, 11, day, hour).timestamp()


def policy(tmp_path):
    from event_policy import EventPolicy
    cfg = SmartSettingsStore.defaults()
    cfg.update(enabled=True, meeting_enabled=False)
    return EventPolicy(cfg, tmp_path / 'state.json')


def test_failed_request_releases_last_slot_and_usage_is_not_lost(tmp_path):
    p = policy(tmp_path)
    p.cfg['event_settings']['daily_limit'] = 1
    now = timestamp()
    identity = p.reserve({}, now, kind='manual', check_budget=True)
    assert not p.budget(now)[0]
    p.complete({'usage_known': True, 'total_tokens': 7}, False, now + 1, reservation=identity)
    assert p.budget(now + 2)[0]
    assert p.ledger(now)['success'] == 0 and p.ledger(now)['failed'] == 1
    assert p.state['tokens'] == 7
    identity = p.reserve({}, now + 6, kind='manual', check_budget=True)
    p.complete({'text': '回复', 'usage_known': True, 'total_tokens': 4}, True, now + 7, reservation=identity)
    assert p.ledger(now)['success'] == 1 and not p.budget(now + 8)[0]


def test_care_shares_observation_reservation_success_limit_and_completion_cooldown(tmp_path):
    p = policy(tmp_path)
    p.cfg['event_settings']['daily_limit'] = 1
    now = timestamp()
    identity = p.reserve({}, now, kind='care', check_budget=True)
    assert not p.request_gate(now, 'manual')[0]
    assert not p.budget(now, 'passive')[0]
    p.complete({'text': '好耶', 'usage_known': True, 'total_tokens': 9}, False,
               now + 1, reservation=identity)
    assert p.budget(now + 1, 'care')[0]
    assert not p.request_gate(now + 1, 'care')[0]
    identity = p.reserve({}, now + 7, kind='care', check_budget=True)
    p.complete({'text': '好耶', 'usage_known': True, 'total_tokens': 4}, True,
               now + 8, reservation=identity)
    assert p.ledger(now)['by_kind']['care'] == 1
    assert not p.budget(now + 20, 'manual')[0]
    assert p.state['tokens'] == 13


def test_cross_day_noncritique_and_duplicate_completion(tmp_path):
    p = policy(tmp_path)
    now = timestamp(23)
    identity = p.reserve({}, now, kind='idle', check_budget=True)
    result = {'text': '完成', 'usage_known': True, 'total_tokens': 3}
    p.complete(result, True, now + 7200, reservation=identity)
    p.complete(result, True, now + 7201, reservation=identity)
    assert p.ledger(now)['success'] == 1 and p.ledger(now + 7200)['success'] == 0
    identity = p.reserve({}, now + 7202, kind='user', check_budget=True)
    p.complete(result, True, now + 7203, reservation=identity)
    assert p.ledger(now + 7203)['success'] == 0


def test_reservations_are_atomic_and_restart_does_not_reset_success(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from event_policy import EventPolicy
    p = policy(tmp_path)
    p.cfg['event_settings']['daily_limit'] = 1
    now = timestamp()
    def attempt(_):
        try:
            return p.reserve({}, now, kind='manual', check_budget=True)
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=6) as pool:
        tokens = [t for t in pool.map(attempt, range(6)) if t]
    assert len(tokens) == 1
    p.complete({'text': '完成', 'usage_known': True}, True, now, reservation=tokens[0])
    fresh = EventPolicy(copy.deepcopy(p.cfg), p.path)
    assert not fresh.budget(now)[0] and fresh.ledger(now)['success'] == 1


def test_dynamic_probability_boundary_and_window(tmp_path):
    p = policy(tmp_path)
    morning = timestamp(9)
    # 09:00 仅过约 1/15 活跃时段，尚未超前时不降频；超前消耗（如已用 45/150）则明显降频。
    assert p.probability(40, morning) == 40
    p.ledger(morning)['success'] = 45
    morning_paced = p.probability(40, morning)
    assert 0 < morning_paced < 15
    # 同一已用额度到了傍晚（18:00）时间进度赶上后，概率回升。
    evening = timestamp(18)
    assert p.probability(40, evening) == 40
    # 剩余不足 30% 时在夜间前继续受低余量平滑收紧保护，23:00 后不再额外压低。
    p.ledger(evening)['success'] = 120
    assert p.probability(40, timestamp(16)) < 40
    assert p.probability(85, timestamp(16)) > p.probability(40, timestamp(16))
    assert p.probability(40, timestamp(23)) == p.probability(40, timestamp(24 - 1))
    p.cfg['event_settings']['dynamic_probability'] = False
    assert p.probability(40, morning) == 40


def test_idle_once_survives_reload_and_midnight_but_user_return_rearms(tmp_path):
    from event_policy import EventPolicy
    p = policy(tmp_path)
    now = timestamp(23)
    info = {'is_idle': True, 'idle_seconds': 400, 'idle_known': True}
    assert p.idle_candidate(info, now)
    assert not p.idle_candidate(info, now + 1)
    fresh = EventPolicy(p.cfg, p.path)
    assert not fresh.idle_candidate(info, now + 7200)
    assert fresh.idle_active
    fresh.note_user_activity(now + 7201)
    assert not fresh.idle_active
    assert fresh.idle_candidate(info, now + 7600)


def test_short_window_counts_consume_once_and_cloud_totals_are_independent(tmp_path):
    p = policy(tmp_path)
    now = timestamp()
    for i in range(4):
        p.record_interaction('click', now + i * .1)
    candidate = p.take_interaction(now + .4)
    assert candidate['interaction'] == 'click' and candidate['count'] == 4
    assert p.take_interaction(now + 2) is None
    p.record_interaction('fling', now + 3)
    assert p.take_interaction(now + 4)['interaction'] == 'fling'
    reports = p.interaction_reports(now + 5)
    assert reports[-1]['counts']['click'] == 4 and reports[-1]['counts']['fling'] == 1
    assert reports[-1]['counts']['candidate'] == 2
    assert p.interaction_reports(now + 6) == reports


def test_stable_event_id_only_draws_once_and_legacy_mode_shares_success_ledger(tmp_path):
    p = policy(tmp_path)
    now = timestamp()
    assert p.consume_event('event-A', now)
    assert not p.consume_event('event-A', now + 10000)
    p.cfg['strategy'] = 'legacy'
    p.cfg['event_settings']['daily_limit'] = 1
    identity = p.reserve({}, now, kind='manual', check_budget=True)
    p.complete({'text': '旧版成功', 'usage_known': True}, True, now + 1, reservation=identity)
    p.cfg['strategy'] = 'events'
    assert not p.budget(now + 2)[0]


def test_short_window_accumulates_separate_clicks_and_expires_old_ones(tmp_path):
    p = policy(tmp_path)
    now = timestamp()
    for i in range(3):
        p.record_interaction('click', now + i)
        assert p.take_interaction(now + i + .8) is None
    p.record_interaction('click', now + 3)
    batch = p.take_interaction(now + 3.8)
    assert batch and batch['interaction'] == 'click' and batch['count'] == 4
    assert p.take_interaction(now + 4.8) is None
    for i in range(3):
        p.record_interaction('click', now + 10 + i)
        assert p.take_interaction(now + 10 + i + .8) is None
    p.record_interaction('click', now + 30)
    assert p.take_interaction(now + 30.8) is None
    assert p.interaction_reports(now + 31)[-1]['counts']['click'] == 8


def test_migration_preserves_known_critique_attempts_without_charging_old_chats(tmp_path):
    import json

    from event_policy import EventPolicy
    now = timestamp()
    path = tmp_path / 'state.json'
    path.write_text(json.dumps({'day': '2026-11-21', 'calls': [now, now, now],
                               'requests_by_kind': {'manual': 1, 'user': 2}}), encoding='utf-8')
    p = EventPolicy(SmartSettingsStore.defaults(), path)
    assert p.ledger(now)['success'] == 1
    assert p.ledger(now)['imported_attempts'] == 1
    fresh = EventPolicy(p.cfg, path)
    assert fresh.ledger(now)['success'] == 1
