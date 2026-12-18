"""Codex本地事件与低功耗监听；假文件/时钟，不读取用户真实会话。"""
import json
from datetime import UTC, datetime

import pytest
from PyQt6.QtWidgets import QApplication

from codex_monitor import CodexMonitor, SessionTail, classify_tool

APP = QApplication.instance() or QApplication(['codex-monitor-tests'])


@pytest.mark.parametrize(('name', 'args', 'expected'), [
    ('exec', 'text(await tools.apply_patch("*** Begin Patch"))', 'edit'),
    ('functions.exec', 'await tools.exec_command({cmd:"Get-Content -Encoding UTF8 app.py"})', 'read'),
    ('exec_command', json.dumps({'cmd': 'rg -n state app.py'}), 'read'),
    ('exec_command', json.dumps({'cmd': 'python -m pytest tests/'}), 'test'),
    ('exec', 'await tools.exec_command({cmd:"git status --short"})', 'read'),
    ('exec_command', json.dumps({'cmd': 'Set-Content -Encoding UTF8 app.py hi'}), 'edit'),
    ('view_image', json.dumps({'path': 'x.png'}), 'read'),
    ('request_user_input_async', '{}', 'wait'), ('wait', '{}', 'tool'),
    ('exec', 'text("请编辑文件，只是文案")', 'tool'),
])
def test_tool_detail(name, args, expected):
    assert classify_tool(name, args) == expected


def row(kind, now, **payload):
    return json.dumps({'timestamp': datetime.fromtimestamp(now, UTC).isoformat(),
                       'type': kind, 'payload': payload}, ensure_ascii=False).encode() + b'\n'


def test_incremental_partial_utf8_terminal_and_stale(tmp_path):
    now = 1800000000
    path = tmp_path / 'rollout-test.jsonl'
    path.write_bytes(row('event_msg', now, type='task_started', turn_id='a'))
    tail = SessionTail(path)
    tail.read(now)
    assert tail.state_at(now) == 'think'
    data = row('response_item', now + 1, type='custom_tool_call', name='exec', call_id='c',
               input='await tools.apply_patch("中文")')
    with path.open('ab') as stream:
        stream.write(data[:-3])
    tail.read(now + 1)
    assert tail.state_at(now + 1) == 'think'
    with path.open('ab') as stream:
        stream.write(data[-3:])
    tail.read(now + 1)
    assert tail.state_at(now + 1) == 'edit'
    assert tail.offset == path.stat().st_size
    with path.open('ab') as stream:
        stream.write(row('response_item', now + 2, type='custom_tool_call_output', call_id='c', output='ok'))
        stream.write(row('event_msg', now + 3, type='task_complete', turn_id='a'))
    tail.read(now + 3)
    assert tail.state_at(now + 3) == 'success'
    assert tail.state_at(now + 10) == 'idle'
    path.write_bytes(row('event_msg', now - 4000, type='task_started'))
    tail.read(now + 20)
    assert tail.state_at(now + 20) == 'idle'


def test_parallel_calls_do_not_return_to_think_early(tmp_path):
    now = 1800000000
    path = tmp_path / 'rollout-parallel.jsonl'
    path.write_bytes(b''.join([
        row('event_msg', now, type='task_started'),
        row('response_item', now, type='function_call', name='exec_command', call_id='a', arguments='{"cmd":"rg todo"}'),
        row('response_item', now + 1, type='custom_tool_call', name='apply_patch', call_id='b', input='patch'),
        row('response_item', now + 2, type='function_call_output', call_id='a', output='found'),
    ]))
    tail = SessionTail(path)
    tail.read(now + 2)
    assert tail.state_at(now + 2) == 'edit'
    with path.open('ab') as stream:
        stream.write(row('event_msg', now + 3, type='turn_aborted'))
    tail.read(now + 3)
    assert tail.state_at(now + 3) == 'cancelled'


def test_initial_tail_is_bounded_and_does_not_replay_old_results(tmp_path):
    now = 1800000000
    path = tmp_path / 'rollout-large.jsonl'
    path.write_bytes(b'x' * 2000000 + b'\n' + row('event_msg', now - 1000, type='task_complete'))
    tail = SessionTail(path)
    assert tail.read(now) <= 524288
    assert tail.state_at(now) == 'idle'


def test_worker_sleep_policy_and_close(tmp_path):
    monitor = CodexMonitor(root=tmp_path / 'missing', process_check=lambda: False, autostart=False)
    assert monitor.poll_delay(False, False) == 30
    assert monitor.poll_delay(True, False) == 5
    assert monitor.poll_delay(True, True) == 1
    monitor.set_enabled(False)
    assert not monitor.watcher.files()
    monitor.close()
    monitor.close()


def test_new_directory_notification_discovers_immediately(tmp_path):
    now = 1800000000
    day = tmp_path / datetime.fromtimestamp(now).strftime('%Y/%m/%d')
    day.mkdir(parents=True)
    monitor = CodexMonitor(root=tmp_path, autostart=False)
    try:
        monitor.poll(now, True)
        path = day / 'rollout-new.jsonl'
        path.write_bytes(row('event_msg', now + 1, type='task_started'))
        monitor.watcher.directoryChanged.emit(str(day))
        assert monitor.poll(now + 1, True)['state'] == 'think'
    finally:
        monitor.close()


def test_disable_reenable_emits_unchanged_active_state(tmp_path):
    now = 1800000000
    day = tmp_path / datetime.fromtimestamp(now).strftime('%Y/%m/%d')
    day.mkdir(parents=True)
    (day / 'rollout-current.jsonl').write_bytes(row('event_msg', now, type='task_started'))
    monitor = CodexMonitor(root=tmp_path, autostart=False)
    received = []
    monitor.changed.connect(received.append)
    try:
        monitor.poll(now, True)
        monitor.set_enabled(False)
        monitor.set_enabled(True)
        monitor.poll(now + 1, True)
        assert [r['state'] for r in received] == ['think', 'idle', 'think']
        path = day / 'rollout-current.jsonl'
        with path.open('ab') as stream:
            stream.write(row('event_msg', now + 2, type='error'))
        assert monitor.poll(now + 2, True)['state'] == 'error'
    finally:
        monitor.close()


def test_worker_recovers_from_detection_error(tmp_path):
    from PyQt6.QtTest import QTest

    calls = []
    def check():
        calls.append(True)
        if len(calls) == 1:
            raise OSError('模拟进程查询失败')
        return False
    monitor = CodexMonitor(root=tmp_path, process_check=check)
    try:
        QTest.qWait(80)
        assert monitor.thread.is_alive()
        monitor.wake.set()
        QTest.qWait(80)
        assert len(calls) >= 2
    finally:
        monitor.close()


def test_parallel_sessions_new_file_and_process_exit(tmp_path):
    now = 1800000000
    day = tmp_path / datetime.fromtimestamp(now).strftime('%Y/%m/%d')
    day.mkdir(parents=True)
    first = day / 'rollout-a.jsonl'
    first.write_bytes(row('event_msg', now, type='task_started'))
    monitor = CodexMonitor(root=tmp_path, process_check=lambda: True, autostart=False)
    try:
        assert monitor.poll(now, True)['state'] == 'think'
        second = day / 'rollout-b.jsonl'
        second.write_bytes(row('event_msg', now + 1, type='task_complete'))
        assert monitor.poll(now + 11, True)['state'] == 'think'
        with first.open('ab') as stream:
            stream.write(row('response_item', now + 12, type='custom_tool_call', name='apply_patch', input='patch'))
        assert monitor.poll(now + 12, True)['state'] == 'edit'
        assert monitor.poll(now + 13, False)['state'] == 'idle'
    finally:
        monitor.close()


def test_real_file_notification_wakes_background_reader(tmp_path):
    import time

    from PyQt6.QtTest import QTest

    now = time.time()
    day = tmp_path / datetime.fromtimestamp(now).strftime('%Y/%m/%d')
    day.mkdir(parents=True)
    path = day / 'rollout-live.jsonl'
    path.write_bytes(row('event_msg', now, type='task_started'))
    monitor = CodexMonitor(root=tmp_path, process_check=lambda: True)
    received = []
    monitor.changed.connect(received.append)
    try:
        deadline = time.monotonic() + 4
        while not monitor.watcher.files() and time.monotonic() < deadline:
            QTest.qWait(10)
        assert str(path) in monitor.watcher.files()
        with path.open('ab') as stream:
            stream.write(row('response_item', time.time(), type='custom_tool_call', name='apply_patch', input='patch'))
        deadline = time.monotonic() + 3
        while not any(r['state'] == 'edit' for r in received) and time.monotonic() < deadline:
            QTest.qWait(10)
        assert any(r['state'] == 'edit' for r in received)
        assert all(set(r) == {'state', 'changed', 'connected'} for r in received)
    finally:
        monitor.close()
    assert not monitor.thread.is_alive()
