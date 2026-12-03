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

    def start(self):
        self.started = True

    def close(self):
        self.closed = True

    def clear(self):
        self.cleared = True

    def read(self):
        frame, self.frame = self.frame, None
        return frame

    def check(self):
        pass

    def play(self, rate, data):
        self.played.append((rate, data))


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
        assert received[0]['setup']['model'] == 'models/gemini-3.8-live'
        assert 'audio' in received[1]['realtimeInput']
        assert ('output', '你好') in notices
        assert sum(e[0] == 'finished' for e in notices) == 1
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
