"""本机模拟协议，不访问实际IDE后端。"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hakimi_config import ThemeStore
from hakimi_transport import ThemeLink, sse_frames


def test_settings_and_sse_limits(tmp_path):
    store = ThemeStore(tmp_path / 'theme.json')
    cfg = store.load()
    assert not cfg['enabled']
    store.save(cfg)
    assert store.load() == cfg
    with pytest.raises(ValueError):
        store.save(dict(cfg, port=0))
    class Response:
        def iter_lines(self, **kwargs):
            return iter([b'event: work-state', b'data: {"state":', b'data: "think"}', b'',
                         b'event: unknown', b'data: {}', b''])
    assert list(sse_frames(Response(), threading.Event())) == [('work-state', {'state': 'think'})]
    with pytest.raises(ValueError):
        ThemeLink(19829, print, print).send('/api/pet-prefs', {'key': 'forbidden'})
    with pytest.raises(ValueError):
        ThemeLink(19829, print, print).send('/api/pet-visibility', {'visible': True})
    with pytest.raises(ValueError):
        ThemeLink(19829, print, print).send('/api/pet-dock', {'dockMode': 'composer'})


def test_idle_sse_uses_long_read_timeout(monkeypatch):
    timeouts = []
    class Response:
        def __init__(self):
            self.headers = {'Content-Type': 'text/event-stream'}
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def raise_for_status(self):
            pass
        def close(self):
            pass
        def iter_lines(self, **kwargs):
            yield from [b': heartbeat after 30 seconds', b'', b'event: work-state',
                        b'data: {"state":"idle"}', b'']
    class Session(Response):
        def get(self, url, **kwargs):
            timeouts.append(kwargs['timeout'])
            return Response()
    monkeypatch.setattr('hakimi_transport.requests.Session', Session)
    link = ThemeLink(19829, lambda *args: link.stop(), lambda msg: None)
    link._events()
    assert timeouts == [(2, 120)]


def test_independent_events_commands_and_exit():
    received, posts, statuses, gets = [], [], [], []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            gets.append(self.path)
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream' if self.path == '/api/events' else 'application/json')
            self.end_headers()
            self.wfile.write(b'event: work-state\ndata: {"state":"tool"}\n\n' if self.path == '/api/events' else b'{"visible":true}')
            if self.path == '/api/events':
                self.wfile.flush()
                time.sleep(.7)
        def do_POST(self):
            posts.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{}')
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    link = ThemeLink(server.server_port, lambda *data: received.append(data), statuses.append)
    try:
        link.start()
        link.send('/api/theme-preset', {'themePreset': 'aurora'})
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and (not received or not posts):
            time.sleep(.02)
        assert received[0] == ('work-state', {'state': 'tool'})
        assert '/api/pet-visibility' not in gets
        assert all(path != '/api/pet-visibility' for path, _ in posts)
        assert ('/api/theme-preset', {'themePreset': 'aurora'}) in posts
        link.stop()
        link.thread.join(4)
        assert not link.thread.is_alive()
        assert all(path != '/api/pet-visibility' for path, _ in posts)
    finally:
        link.stop()
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize('original_visible', [False, True])
def test_disconnect_reconnect_never_controls_original_visibility(original_visible):
    posts, statuses, connections, gets = [], [], [], []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            gets.append(self.path)
            self.send_response(200)
            events = self.path == '/api/events'
            self.send_header('Content-Type', 'text/event-stream' if events else 'application/json')
            self.end_headers()
            if events:
                connections.append(True)
                self.wfile.write(b'event: cdp-status\ndata: {"connected":true}\n\n')
                self.wfile.flush()
                if len(connections) == 1:
                    time.sleep(.4)
                else:
                    time.sleep(.25)
                    self.wfile.write(b'event: visibility\ndata: {"visible":true}\n\n')
                    self.wfile.flush()
                    time.sleep(2)
            else:
                self.wfile.write(json.dumps({'visible': original_visible}).encode())
        def do_POST(self):
            posts.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{}')
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    link = ThemeLink(server.server_port, lambda *args: None, statuses.append)
    try:
        link.start()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and len(connections) < 2:
            time.sleep(.02)
        time.sleep(.5)
        assert '/api/pet-visibility' not in gets
        assert not posts
        assert len(connections) >= 2 and any('中断' in status for status in statuses)
        link.stop()
        link.thread.join(4)
        assert not posts
        assert not link.thread.is_alive()
    finally:
        link.stop()
        server.shutdown()
        server.server_close()


def test_missing_initial_rect_is_retried_and_idle_stream_can_stop():
    rect_calls, received, ended = [], [], threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            if self.path == '/api/events':
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                self.wfile.write(b': keepalive\n\n')
                self.wfile.flush()
                ended.wait(6)
                return
            rect_calls.append(self.path) if self.path == '/api/composer-rect' else None
            self.send_response(503 if len(rect_calls) == 1 and self.path == '/api/composer-rect' else 200)
            self.end_headers()
            self.wfile.write(b'{"rect":{"visible":true,"relTop":0.8}}')
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    link = ThemeLink(server.server_port, lambda *args: received.append(args), lambda msg: None)
    try:
        link.start()
        until = time.monotonic() + 5
        while not received and time.monotonic() < until:
            time.sleep(.02)
        assert received == [('composer-rect', {'visible': True, 'relTop': .8})]
        link.stop()
        link.thread.join(1)
        link.stream_thread.join(3)
        assert not link.thread.is_alive() and not link.stream_thread.is_alive()
    finally:
        link.stop()
        ended.set()
        server.shutdown()
        server.server_close()
