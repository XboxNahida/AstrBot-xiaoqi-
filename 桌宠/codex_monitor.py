"""本地只读Codex状态：后台增量读取、文件通知唤醒，不保留或上传会话正文。"""
import json
import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QFileSystemWatcher, QObject, pyqtSignal

LIMIT = 524288
ACTIVE = {'think', 'tool', 'read', 'edit', 'test', 'wait'}
TERMINAL = {'result', 'success', 'error', 'cancelled'}
LOG = logging.getLogger(__name__)


def classify_tool(name, arguments):
    name = str(name).rsplit('.', 1)[-1].lower()
    if name in ('request_user_input', 'request_user_input_async'):
        return 'wait'
    if name in ('apply_patch', 'write_file', 'edit_file', 'replace_file_content', 'multi_replace_file_content'):
        return 'edit'
    if name in ('read_file', 'view_file', 'view_image', 'list_dir', 'rg', 'search_files'):
        return 'read'
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else arguments
    except (ValueError, TypeError):
        args = None
    if isinstance(args, dict):
        code = str(args.get('cmd', args.get('command', args.get('code', ''))))
    else:
        code = str(arguments)
    if name in ('exec', 'js'):
        if re.search(r'\btools\.(?:apply_patch|write_file|edit_file)\s*\(', code):
            return 'edit'
        # 只识别实际命令字段，避免把普通输出文案当成编辑操作。
        commands = re.findall(r'\b(?:cmd|command)\s*:\s*("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')', code)
        if not commands:
            return 'tool'
        code = '\n'.join(commands)
    elif name not in ('exec_command', 'run_command', 'shell_command'):
        return 'tool'
    if re.search(r'\b(?:apply_patch|Set-Content|Add-Content|Out-File|write_text|write_bytes)\b|\bsed\s+-i\b', code, re.IGNORECASE):
        return 'edit'
    if re.search(r'\b(?:pytest|ctest|unittest|ruff)\b|\b(?:npm|pnpm|cargo|dotnet)\s+(?:test|build)\b|\brelease_build\.py\b', code, re.IGNORECASE):
        return 'test'
    if re.search(r'\b(?:Get-Content|Get-ChildItem|Select-String|rg|cat|head|tail|less|ls|read_text|read_bytes)\b|\bgit\s+(?:diff|status|show|log)\b', code, re.IGNORECASE):
        return 'read'
    return 'tool'


class SessionTail:
    def __init__(self, path):
        self.path = Path(path)
        self.offset = 0
        self.partial = b''
        self.initial = True
        self.state, self.changed = 'idle', 0.
        self.pending = {}
        self.turn = None

    def read(self, now):
        try:
            size = self.path.stat().st_size
            reset = size < self.offset
            if reset:
                self.offset, self.partial = 0, b''
                self.state, self.pending = 'idle', {}
                self.initial = True
            with self.path.open('rb') as stream:
                if self.initial and size > LIMIT:
                    stream.seek(size - LIMIT)
                    stream.readline()
                    self.offset = stream.tell()
                stream.seek(self.offset)
                data = stream.read(LIMIT)
                self.offset = stream.tell()
            self.initial = False
        except OSError:
            self.state = 'idle'
            return 0
        lines = (self.partial + data).split(b'\n')
        self.partial = lines.pop()
        if len(self.partial) > LIMIT:
            self.partial = b''
        for line in lines:
            try:
                event = json.loads(line)
                stamp = datetime.fromisoformat(event['timestamp']).timestamp()
                payload = event.get('payload', {})
                if not isinstance(payload, dict) or stamp > now + 60:
                    continue
                self.consume(event.get('type'), payload, stamp)
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                continue
        return len(data)

    def consume(self, kind, payload, stamp):
        typ = payload.get('type')
        state = None
        if kind == 'event_msg':
            if typ == 'task_started':
                self.pending.clear()
                self.turn = payload.get('turn_id')
                state = 'think'
            elif typ in ('task_complete', 'turn_aborted'):
                if self.turn and payload.get('turn_id') and payload['turn_id'] != self.turn:
                    return
                self.pending.clear()
                state = 'success' if typ == 'task_complete' else 'cancelled'
            elif typ == 'error':
                self.pending.clear()
                state = 'error'
        elif kind == 'response_item':
            if typ in ('function_call', 'custom_tool_call'):
                state = classify_tool(payload.get('name'), payload.get('arguments', payload.get('input', '')))
                self.pending[payload.get('call_id', '')] = state
                if len(self.pending) > 128:
                    self.pending.pop(next(iter(self.pending)))
            elif typ in ('function_call_output', 'custom_tool_call_output'):
                self.pending.pop(payload.get('call_id'), None)
                state = next(reversed(self.pending.values())) if self.pending else 'think'
            elif typ == 'reasoning' or (typ == 'message' and payload.get('role') == 'assistant'):
                if payload.get('phase') in ('final_answer', 'final'):
                    self.pending.clear()
                    state = 'result'
                else:
                    state = next(reversed(self.pending.values())) if self.pending else 'think'
        if state and stamp >= self.changed:
            self.state, self.changed = state, stamp

    def state_at(self, now):
        age = now - self.changed
        if age > (6 if self.state in TERMINAL else 900) or age < -60:
            return 'idle'
        return self.state


def codex_running():
    import psutil
    try:
        return any((p.info['name'] or '').lower() in ('codex.exe', 'codex', 'codex.app')
                   for p in psutil.process_iter(['name']))
    except psutil.Error:
        return False


class CodexMonitor(QObject):
    changed = pyqtSignal(dict)
    paths_changed = pyqtSignal(list)

    def __init__(self, parent=None, *, root=None, process_check=None, autostart=True):
        super().__init__(parent)
        self.root = Path(root) if root is not None else Path.home() / '.codex/sessions'
        self.process_check = process_check or codex_running
        self.enabled, self.closed = True, False
        self.wake, self.stop = threading.Event(), threading.Event()
        self.rescan = threading.Event()
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self._wake)
        self.watcher.directoryChanged.connect(self._directory_changed)
        self.paths_changed.connect(self._watch)
        self.thread = None
        self._tails, self._dirs = {}, set()
        self._discovered, self._last_scan = False, 0.
        self._last_snapshot = None
        if autostart:
            self.start()

    def start(self):
        if self.thread is None and not self.closed:
            self.thread = threading.Thread(target=self._run, daemon=True, name='Codex只读状态')
            self.thread.start()

    @staticmethod
    def poll_delay(running, active):
        return 1 if running and active else 5 if running else 30

    def _wake(self, *_args):
        self.wake.set()

    def _directory_changed(self, *_args):
        self.rescan.set()
        self.wake.set()

    def _watch(self, paths):
        if self.closed or not self.enabled:
            return
        old = set(self.watcher.files() + self.watcher.directories())
        wanted = set(paths)
        if old - wanted:
            self.watcher.removePaths(sorted(old - wanted))
        if wanted - old:
            self.watcher.addPaths(sorted(wanted - old))

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if self.enabled == enabled or self.closed:
            return
        self.enabled = enabled
        self._last_snapshot = None
        if not enabled:
            paths = self.watcher.files() + self.watcher.directories()
            if paths:
                self.watcher.removePaths(paths)
            self.changed.emit({'state': 'idle', 'changed': 0., 'connected': False})
        self.wake.set()

    def _discover(self, now):
        # 初次只做一次目录发现；后续只扫当天和正在跟踪的会话所在日，避免递归轮询历史。
        today = self.root / datetime.fromtimestamp(now).strftime('%Y/%m/%d')
        if not self._discovered:
            files = list(self.root.glob('*/*/*/rollout-*.jsonl'))
            self._discovered = True
        else:
            dirs = {today, *self._dirs}
            files = [path for directory in dirs for path in directory.glob('rollout-*.jsonl')]
        timed = []
        for path in files:
            try:
                timed.append((path.stat().st_mtime, path))
            except OSError:
                continue
        paths = [path for _stamp, path in sorted(timed, reverse=True)[:24]]
        self._tails = {path: self._tails.get(path) or SessionTail(path) for path in paths}
        self._dirs = {p.parent for p in paths}
        directories = {self.root, today.parent.parent, today.parent, today, *self._dirs}
        self.paths_changed.emit([str(p) for p in [*directories, *paths] if p.exists()])
        self._last_scan = now

    def poll(self, now, running):
        if not running or not self.enabled:
            snapshot = {'state': 'idle', 'changed': 0., 'connected': False}
            self.paths_changed.emit([])
            identity = None
        else:
            if self.rescan.is_set() or now - self._last_scan >= 10:
                self.rescan.clear()
                self._discover(now)
            for tail in self._tails.values():
                tail.read(now)
            live = [(tail.changed, tail.state_at(now), str(tail.path), str(tail.turn)) for tail in self._tails.values()
                    if tail.state_at(now) != 'idle']
            # 活跃会话优先，另一个会话结束不会把正在编辑的会话盖成空闲。
            active = [row for row in live if row[1] in ACTIVE]
            stamp, state, path, turn = max(active or live, default=(0., 'idle', '', ''))
            identity = (path, turn)
            snapshot = {'state': state, 'changed': stamp, 'connected': True}
        # 时间仅用于仲裁，不将每一行日志都推给UI。
        signature = (snapshot['state'], snapshot['connected'], identity)
        if signature != self._last_snapshot and not self.closed:
            self._last_snapshot = signature
            self.changed.emit(snapshot)
        return snapshot

    def _run(self):
        running, checked = False, -float('inf')
        while not self.stop.is_set():
            self.wake.clear()
            now = time.time()
            if self.enabled:
                try:
                    if now - checked >= (5 if running else 30):
                        running, checked = self.process_check(), now
                    snapshot = self.poll(now, running)
                    delay = self.poll_delay(running, snapshot['state'] != 'idle')
                except (OSError, RuntimeError, ValueError):
                    LOG.debug('Codex本地状态读取暂不可用，将自动重试', exc_info=True)
                    running, checked, delay = False, -float('inf'), 30
            else:
                delay = 30
            self.wake.wait(delay)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.stop.set()
        self.wake.set()
        paths = self.watcher.files() + self.watcher.directories()
        if paths:
            self.watcher.removePaths(paths)
        if self.thread:
            self.thread.join(timeout=2)
