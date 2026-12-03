"""动作意图复用、去重及主动文字和免打扰独立。"""
import pytest

from pet_features.events import EventGate, action_key, feed_event


def test_food_reuses_available_actions_and_no_unknown_key():
    actions = {"happy": {"title": "开心"}, "gemini:吃蛋糕": {"title": "吃蛋糕"}}
    assert action_key("eat", actions) == "gemini:吃蛋糕"
    assert action_key("missing", actions) == "happy"
    assert feed_event("fish")["manual"] is True
    assert feed_event("fish")["text"]


def test_dedup_dnd_bounded_and_manual_never_hidden():
    gate = EventGate()
    event = {"id": "a", "source": "system", "text": "温度高", "ttl": 60, "created": 100, "manual": False}
    assert gate.accept(event, 101, dnd=True) is None
    assert gate.accept(dict(event, manual=True), 102, dnd=True)["text"] == "温度高"
    assert gate.accept(event, 103) is None
    assert "1" in gate.flush(104)["text"]
    assert gate.accept(dict(event, id="old"), 200) is None
    for i in range(500):
        gate.accept(dict(event, id=str(i), created=200), 200, dnd=True)
    assert len(gate.pending) <= 50


def test_dnd_drops_expired_status_but_keeps_scheduled_reminders():
    gate = EventGate()
    gate.accept({'id': 'old', 'source': 'system', 'text': '内存96%', 'created': 100, 'ttl': 120}, 100, dnd=True)
    gate.accept({'id': 'todo', 'source': 'reminders', 'text': '喝水', 'created': 100, 'ttl': 120}, 100, dnd=True)
    gate.accept({'id': 'new', 'source': 'system', 'text': 'CPU高', 'created': 290, 'ttl': 120}, 290, dnd=True)
    summary = gate.flush(300)
    assert '内存96%' not in summary['text']
    assert '喝水' in summary['text'] and 'CPU高' in summary['text']
    assert '2条' in summary['text'] and summary['created'] == 300
    assert gate.flush(301) is None


def test_dnd_all_expired_returns_no_bubble_and_clears_queue():
    gate = EventGate()
    gate.accept({'id': 'a', 'source': 'phrases', 'text': '欢迎回来', 'created': 100, 'ttl': 60}, 100, dnd=True)
    assert gate.flush(161) is None
    assert not gate.pending


def test_missing_created_is_stamped_once_and_still_expires():
    gate = EventGate()
    gate.accept({'id': 'a', 'source': 'system', 'text': '高温', 'ttl': 60}, 100, dnd=True)
    assert gate.pending[0]['created'] == 100
    assert gate.flush(161) is None


def test_system_event_has_producer_timestamp(monkeypatch):
    from pet_features.system_features import event
    monkeypatch.setattr('pet_features.system_features.time.time', lambda: 1234)
    assert event('a', 'system', '高温')['created'] == 1234


@pytest.mark.parametrize('source', ['reminder', 'reminders'])
def test_delayed_scheduled_reminder_survives_arrival_ttl(source):
    gate = EventGate()
    item = {'id': 'todo', 'source': source, 'text': '喝水', 'created': 100, 'ttl': 120}
    assert gate.accept(item, 221, dnd=True) is None
    assert len(gate.pending) == 1
    assert '喝水' in gate.flush(1000)['text']
    assert gate.accept(item, 1001) is None


def test_delayed_reminder_shown_immediately_is_marked_as_delayed():
    gate = EventGate()
    item = {'id': 'todo', 'source': 'reminders', 'text': '喝水', 'created': 100, 'ttl': 120}
    accepted = gate.accept(item, 221)
    assert accepted and '延迟' in accepted['text'] and '喝水' in accepted['text']
