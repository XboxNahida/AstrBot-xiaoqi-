"""实际本地WebSocket回环，不打开麦克风或播放器。"""
import asyncio
import base64
import json

import pytest
from aiohttp import web


class FakeAudio:
    def __init__(self):
        self.started = self.closed = self.cleared = False
        self.played = []
        self.frame = bytes(1280)
        self.muted, self.close_count, self.flushes = False, 0, 0
        self.playing = False

    def start(self):
        self.started = True

    def close(self):
        self.closed = True
        self.close_count += 1

    def clear(self):
        self.cleared = True
        self.playing = False

    def set_muted(self, value):
        self.muted = value
        self.frame = None

    def finish_output(self):
        self.flushes += 1

    def read(self):
        frame, self.frame = self.frame, None
        return frame

    def check(self):
        pass

    def play(self, rate, data):
        self.played.append((rate, data))
        self.playing = True


@pytest.mark.parametrize('binary_json', [False, True])
def test_real_loopback_setup_audio_interrupt_and_release(binary_json):
    from live_voice.config import LiveStore
    from live_voice.session import LiveSession
    async def exercise():
        audio, received, notices = FakeAudio(), [], []
        async def handler(request):
            assert request.headers['x-goog-api-key'] == 'test-only'
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            received.append(await ws.receive_json())
            assert not audio.started
            async def send(packet):
                if binary_json:
                    await ws.send_bytes(json.dumps(packet, ensure_ascii=False).encode('utf-8'))
                else:
                    await ws.send_json(packet)
            await send({'setupComplete': {}})
            received.append(await ws.receive_json())
            await send({'serverContent': {'modelTurn': {'parts': [{'inlineData': {
                'mimeType': 'audio/pcm;rate=24000', 'data': base64.b64encode(bytes(48)).decode()}}]},
                'outputTranscription': {'text': '你好'}, 'generationComplete': True}})
            await send({'serverContent': {'interrupted': True,
                'modelTurn': {'parts': [{'inlineData': {'mimeType': 'audio/pcm;rate=24000',
                    'data': base64.b64encode(bytes(48)).decode()}}]},
                'outputTranscription': {'text': '你好'}, 'turnComplete': True}})
            await ws.close()
            return ws
        app = web.Application()
        app.router.add_get('/live', handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        session = LiveSession(f'ws://127.0.0.1:{port}/live', {'x-goog-api-key': 'test-only'},
                              LiveStore.defaults(), '测试人格', audio, lambda *e: notices.append(e))
        try:
            await session.run_async()
        finally:
            await runner.cleanup()
        assert audio.started and audio.closed and audio.cleared
        assert audio.played == [(24000, bytes(48))]
        assert audio.flushes == 1 and audio.close_count == 1
        assert received[0]['setup']['model'] == 'models/gemini-3.8-live'
        assert 'audio' in received[1]['realtimeInput']
        assert ('output', '你好') in notices
        assert sum(e[0] == 'finished' for e in notices) == 1
    asyncio.run(exercise())


def test_mute_sends_end_marker_and_never_sends_muted_pcm():
    from live_voice.config import LiveStore
    from live_voice.session import LiveSession
    async def exercise():
        audio, notices = FakeAudio(), []
        audio.frame = None
        sent = []
        session = LiveSession('ws://127.0.0.1', {}, LiveStore.defaults(), '', audio,
                              lambda *e: notices.append(e))
        class WS:
            async def send_json(self, frame):
                sent.append(frame)
        session.set_muted(True)
        task = asyncio.create_task(session._send(WS()))
        await asyncio.sleep(.04)
        assert audio.muted and sent == [{'realtimeInput': {'audioStreamEnd': True}}]
        audio.frame = bytes(1280)
        await asyncio.sleep(.03)
        assert len(sent) == 1
        session.set_muted(False)
        await asyncio.sleep(.03)
        audio.frame = b'\x01\x00' * 640
        await asyncio.sleep(.03)
        session.stopped.set()
        await task
        assert not audio.muted and len(sent) == 2
        assert 'audio' in sent[-1]['realtimeInput']
    asyncio.run(exercise())


@pytest.mark.parametrize('action', ['stop', 'timeout', 'bad_key'])
def test_stop_timeout_and_rejection_never_start_microphone(action):
    from live_voice.config import LiveStore
    from live_voice.session import LiveSession
    async def exercise():
        audio, notices = FakeAudio(), []
        async def handler(request):
            if action == 'bad_key':
                return web.Response(status=401, text='must-not-echo-secret')
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.receive_json()
            if action == 'stop':
                session.stop()
            async for _ in ws:
                pass
            return ws
        app = web.Application()
        app.router.add_get('/live', handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        cfg = LiveStore.defaults()
        cfg['setup_timeout'] = .1  # 直接测试会话超时，不写入用户配置。
        session = LiveSession(f'ws://127.0.0.1:{port}/live', {}, cfg, '', audio, lambda *e: notices.append(e))
        try:
            await session.run_async()
        finally:
            await runner.cleanup()
        assert not audio.started and audio.closed
        assert notices[-1][0] == 'finished'
        assert 'must-not-echo-secret' not in repr(notices)
        if action != 'stop':
            assert any(e[0] == 'error' for e in notices)
    asyncio.run(exercise())


def test_stop_during_driver_initialization_does_not_race_close_or_block_loop():
    import threading

    from live_voice.config import LiveStore
    from live_voice.session import LiveSession
    async def exercise():
        entered, release = threading.Event(), threading.Event()
        audio, notices = FakeAudio(), []
        def start():
            entered.set()
            assert release.wait(3)
            audio.started = True
        audio.start = start
        async def handler(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.receive_json()
            await ws.send_json({'setupComplete': {}})
            async for _ in ws:
                pass
            return ws
        app = web.Application()
        app.router.add_get('/live', handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        session = LiveSession(f'ws://127.0.0.1:{port}/live', {}, LiveStore.defaults(), '', audio,
                              lambda *e: notices.append(e))
        task = asyncio.create_task(session.run_async())
        try:
            async with asyncio.timeout(2):
                while not entered.is_set():
                    await asyncio.sleep(.005)
            session.stop()
            session.stop()  # 快捷键连按/重复挂断不能在清理期间再次cancel。
            await asyncio.sleep(.03)
            assert not audio.closed
            release.set()
            await asyncio.wait_for(task, 2)
            assert audio.closed and audio.close_count == 1
            assert not any(kind == 'ready' for kind, _ in notices)
        finally:
            release.set()
            await runner.cleanup()
    asyncio.run(exercise())
