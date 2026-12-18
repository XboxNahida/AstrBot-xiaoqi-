"""单个Live会话的异步网络生命周期；无自动重试或重连。"""
import asyncio
import json
import logging
import ssl
import threading

import aiohttp
import certifi

from .protocol import audio_frame, events, setup_frame


class LiveSession:
    def __init__(self, url, headers, cfg, system, audio, notify):
        self.url, self.headers, self.cfg = url, headers, dict(cfg)
        self.system, self.audio, self.notify = system, audio, notify
        self.stopped = threading.Event()
        self.muted = threading.Event()
        self.playback_active = False
        self.loop, self.task = None, None

    def stop(self):
        if self.stopped.is_set():
            return
        self.stopped.set()
        # 不在Qt线程关闭PortAudio流或等待网络。
        if self.loop is not None and not self.loop.is_closed():
            try:
                self.loop.call_soon_threadsafe(self._cancel)
            except RuntimeError:
                pass

    def _cancel(self):
        if self.task is not None:
            self.task.cancel()

    def set_muted(self, muted):
        if muted:
            self.muted.set()
        else:
            self.muted.clear()

    def _playback(self, active):
        if self.playback_active != active:
            self.playback_active = active
            self.notify('speaking' if active else 'playback_idle', None)

    def run(self):
        asyncio.run(self.run_async())

    async def _receive(self, ws, *, initialize=False):
        message = await ws.receive()
        if message.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
            if message.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED):
                raise ValueError('实时语音连接已关闭，请检查配额、Live模型及中转日志后手动重连')
            raise ValueError('实时语音连接异常，未收到有效JSON数据')
        try:
            packet = json.loads(message.data)
            if not isinstance(packet, dict):
                raise TypeError('无效的响应类型')
            parsed = events(packet)
        except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError('实时语音响应格式无效，请核对中转协议') from exc
        for kind, payload in parsed:
            if self.stopped.is_set():
                return False
            if kind == 'ready':
                if initialize:
                    return True
                continue
            if initialize:
                # 初始化前不允许播放、采集或显示伪通话结果。
                continue
            if kind == 'audio':
                self.audio.play(*payload)
                self._playback(True)
            elif kind == 'interrupted':
                self.audio.clear()
                self._playback(False)
                self.notify(kind, payload)
            elif kind in ('generation_complete', 'turn_complete'):
                if self.playback_active:
                    self.audio.finish_output()
                self.notify(kind, payload)
            else:
                self.notify(kind, payload)
        return False

    async def _listen(self, ws):
        while not self.stopped.is_set():
            await self._receive(ws)

    async def _send(self, ws):
        applied_mute = False
        while not self.stopped.is_set():
            self.audio.check()
            muted = self.muted.is_set()
            if muted != applied_mute:
                self.audio.set_muted(muted)
                applied_mute = muted
                if muted:
                    await ws.send_json({'realtimeInput': {'audioStreamEnd': True}})
            pcm = self.audio.read()
            if self.playback_active and not self.audio.playing:
                self._playback(False)
            if pcm is not None and not self.muted.is_set():
                await ws.send_json(audio_frame(pcm))
            else:
                await asyncio.sleep(.01)

    async def run_async(self):
        self.loop, self.task = asyncio.get_running_loop(), asyncio.current_task()
        ready, ws, children = False, None, []
        try:
            if self.stopped.is_set():
                return
            tls = ssl.create_default_context(cafile=certifi.where())
            timeout = self.cfg['setup_timeout']
            async with aiohttp.ClientSession(trust_env=False,
                    timeout=aiohttp.ClientTimeout(total=None, sock_connect=timeout)) as client:
                try:
                    async with asyncio.timeout(timeout):
                        ws = await client.ws_connect(self.url, headers=self.headers, ssl=tls,
                            heartbeat=20, max_msg_size=32 * 1024 * 1024)
                        await ws.send_json(setup_frame(self.cfg, self.system))
                        while not ready and not self.stopped.is_set():
                            ready = await self._receive(ws, initialize=True)
                    if self.stopped.is_set():
                        return
                    # 驱动初始化离开网络事件循环。取消时等开流操作退出后统一释放，
                    # 不能一边close一边让尚未结束的初始化线程重新打开设备。
                    startup = asyncio.create_task(asyncio.to_thread(self.audio.start))
                    try:
                        await asyncio.shield(startup)
                    except asyncio.CancelledError:
                        await startup
                        raise
                    if self.stopped.is_set():
                        return
                    self.notify('ready', None)
                    children = [asyncio.create_task(self._listen(ws)), asyncio.create_task(self._send(ws))]
                    done, _ = await asyncio.wait(children, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                finally:
                    for task in children:
                        task.cancel()
                    if children:
                        await asyncio.gather(*children, return_exceptions=True)
                    if ws is not None:
                        if ready and not ws.closed:
                            try:
                                await asyncio.wait_for(ws.send_json({'realtimeInput': {'audioStreamEnd': True}}), .5)
                            except (Exception, asyncio.CancelledError):  # noqa: BLE001 -- 结束帧失败仍须关闭WS。
                                logging.getLogger(__name__).debug('Live结束输入帧未能发送，继续释放连接')
                        await ws.close()
        except asyncio.CancelledError:
            pass
        except TimeoutError:
            self.notify('error', '实时语音连接或初始化超时，请检查Live地址/模型，或增大初始化超时')
        except aiohttp.WSServerHandshakeError as exc:
            hints = {401: '客户端密钥无效', 403: '无访问权限', 404: 'Live路径不存在',
                     429: '配额不足或并发已满', 503: '上游服务暂不可用'}
            self.notify('error', f'实时语音握手失败（HTTP {exc.status}）：' + hints.get(exc.status, '请核对中转与Live模型配置'))
        except (aiohttp.ClientConnectorCertificateError, ssl.SSLError):
            self.notify('error', '实时语音TLS证书校验失败，请检查服务器证书和系统时间；未关闭证书校验')
        except ValueError as exc:
            # 本地协议/音频异常均使用预定义中文，不能输出服务器正文或密钥。
            self.notify('error', str(exc) if str(exc).isascii() is False else '实时语音响应或音频格式无效')
        except Exception:  # noqa: BLE001 -- 网络/驱动线程边界，禁止回显密钥或原始正文。
            self.notify('error', '实时语音网络或音频设备异常，请检查连接、设备占用和权限后手动重试')
        finally:
            await asyncio.to_thread(self.audio.close)
            self.headers = {}
            self.task = None
            self.notify('finished', None)
