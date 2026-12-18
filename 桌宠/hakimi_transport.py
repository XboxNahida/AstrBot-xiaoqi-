"""仅访问回环地址的哈基米事件客户端，不读取IDE内容、不调用模型。"""
import json
import logging
import queue
import socket
import threading
import time

import requests

EVENTS = {'visibility', 'cdp-status', 'prefs', 'work-state', 'composer-rect'}


def sse_frames(response, stopped):
    name, data, size = '', [], 0
    for line in response.iter_lines(chunk_size=1):
        if stopped.is_set():
            return
        if len(line) > 65536:
            raise ValueError('本地事件过长')
        text = line.decode('utf-8')
        if not text:
            if name in EVENTS and data:
                value = json.loads('\n'.join(data))
                if isinstance(value, dict):
                    yield name, value
            name, data, size = '', [], 0
        elif text.startswith('event:'):
            name = text[6:].strip()
        elif text.startswith('data:'):
            size += len(line)
            if size > 65536:
                raise ValueError('本地事件过长')
            data.append(text[5:].lstrip(' '))


class ThemeLink:
    def __init__(self, port, receive, status):
        self.base = f'http://127.0.0.1:{port}'
        self.receive, self.status = receive, status
        self.stopped = threading.Event()
        self.online = threading.Event()
        self.commands = queue.Queue(maxsize=32)
        self.thread = None
        self.stream_thread = None
        self._response = None
        self.rect_at = 0.

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True, name='主题IDE事件')
        self.thread.start()

    def send(self, path, body):
        allowed = {
            '/api/theme-preset': {'themePreset'},
            '/api/pet-prefs': {'petPerchPct', 'sizePx', 'boundToAgy'},
        }
        if path not in allowed or not body or set(body) - allowed[path]:
            raise ValueError('不允许同步此设置')
        try:
            self.commands.put_nowait((path, body))
            return True
        except queue.Full:
            return False

    def stop(self):
        self.stopped.set()
        # 脱离socket的makefile引用后关闭句柄，唤醒Windows阻塞recv；不等待HTTP读锁。
        response = self._response
        if response is not None:
            try:
                stream_socket = response.raw._fp.fp.raw._sock
                handle = stream_socket.detach()
                if handle != -1:
                    socket.socket(fileno=handle).close()
            except (AttributeError, OSError):
                pass
            threading.Thread(target=response.close, daemon=True, name='主题SSE关闭').start()

    def _receive(self, name, body):
        if name == 'composer-rect':
            self.rect_at = time.monotonic()
        if not self.stopped.is_set():
            self.receive(name, body)

    def _call(self, session, path, body=None):
        method = session.get if body is None else session.post
        response = method(self.base + path, **({} if body is None else {'json': body}),
                          timeout=(2, 3), allow_redirects=False)
        with response:
            response.raise_for_status()
            return response.json()

    def run(self):
        # SSE独立读取；只同步获准的偏好，不接管旧桌宠的可见性或生命周期。
        with requests.Session() as session:
            session.trust_env = False
            try:
                # 启动连上后立即拉取一次初始 prefs 与 composer-rect，避免等待下一次广播导致尺寸/停靠延迟。
                try:
                    init_prefs = self._call(session, '/api/pet-prefs')
                    if isinstance(init_prefs, dict) and any(
                            k in init_prefs for k in ('themePreset', 'sizePx', 'care', 'petDockMode', 'petPerchPct')):
                        self.receive('prefs', init_prefs)
                except (requests.RequestException, ValueError):
                    logging.getLogger(__name__).debug('初始IDE偏好暂不可用', exc_info=True)
                try:
                    init_rect = self._call(session, '/api/composer-rect')
                    if isinstance(init_rect, dict) and isinstance(init_rect.get('rect'), dict):
                        self._receive('composer-rect', init_rect['rect'])
                except (requests.RequestException, ValueError):
                    logging.getLogger(__name__).debug('初始输入栏坐标暂不可用，将补拉', exc_info=True)
                self.stream_thread = threading.Thread(target=self._events, daemon=True, name='主题SSE读取')
                self.stream_thread.start()
                next_pull = 0.
                while not self.stopped.wait(.1):
                    now = time.monotonic()
                    if self.online.is_set() and now >= next_pull and now - self.rect_at >= 2.5:
                        next_pull = now + 2.5
                        try:
                            rect = self._call(session, '/api/composer-rect').get('rect')
                            if isinstance(rect, dict):
                                self._receive('composer-rect', rect)
                        except (requests.RequestException, ValueError, AttributeError):
                            logging.getLogger(__name__).debug('补拉输入栏坐标失败，将重试', exc_info=True)
                    try:
                        path, body = self.commands.get_nowait()
                    except queue.Empty:
                        continue
                    try:
                        self._call(session, path, body)
                    except (requests.RequestException, ValueError):
                        logging.getLogger(__name__).debug('同步IDE偏好失败', exc_info=True)
            except (requests.RequestException, ValueError, KeyError):
                if not self.stopped.is_set():
                    self.status('本地主题连接失败；请确认哈基米后端正在运行')
            finally:
                self.stopped.set()

    def _events(self):
        delay = 1
        with requests.Session() as session:
            session.trust_env = False
            while not self.stopped.is_set():
                try:
                    with session.get(self.base + '/api/events', stream=True, timeout=(2, 120),
                                     allow_redirects=False) as response:
                        self._response = response
                        if self.stopped.is_set():
                            break
                        response.raise_for_status()
                        if 'text/event-stream' not in response.headers.get('Content-Type', ''):
                            raise ValueError('本地接口未返回事件流')
                        self.online.set()
                        self.rect_at = 0.
                        self.status('已连接本地IDE；小七独立联动')
                        delay = 1
                        for name, body in sse_frames(response, self.stopped):
                            if not self.stopped.is_set():
                                self._receive(name, body)
                    if not self.stopped.is_set():
                        self.online.clear()
                        self.status('本地IDE连接中断，正在重连')
                except (requests.RequestException, ValueError):
                    if not self.stopped.is_set():
                        self.online.clear()
                        self.status('本地IDE暂不可用，正在重连')
                finally:
                    self._response = None
                if self.stopped.wait(delay):
                    break
                delay = min(10, delay * 2)
