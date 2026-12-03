"""惰性打开PortAudio；录音/播放队列有界，音频仅驻留内存。"""
import hashlib
import logging
import queue
import threading


def devices(sd=None):
    if sd is None:
        import sounddevice as sd
    hosts = sd.query_hostapis()
    rows, seen = [], {}
    for index, device in enumerate(sd.query_devices()):
        for direction in ('input', 'output'):
            if not device['max_' + direction + '_channels']:
                continue
            label = hosts[device['hostapi']]['name'] + ' · ' + device['name']
            key = direction + ':' + label
            ordinal = seen.get(key, 0)
            seen[key] = ordinal + 1
            identity = hashlib.sha256((key + ':' + str(ordinal)).encode('utf-8')).hexdigest()[:24]
            rows.append({'id': identity, 'name': label, 'direction': direction, 'index': index})
    return rows


class AudioIO:
    def __init__(self, *, input_device='', output_device='', volume=80, sd=None):
        self.sd = sd
        self.input_device, self.output_device, self.volume = input_device, output_device, volume
        self.input = self.output = None
        self.rate, self.output_index = None, None
        self.incoming = queue.Queue(maxsize=50)  # 40ms帧，最多2秒积压。
        self.buffer = bytearray()
        self.lock = threading.RLock()
        self.closed, self.error = False, ''

    def _resolve(self, rows, direction, selected):
        if selected:
            row = next((r for r in rows if r['direction'] == direction and r['id'] == selected), None)
            if row:
                return row['index']
        else:
            index = self.sd.default.device[0 if direction == 'input' else 1]
            if any(r['direction'] == direction and r['index'] == index for r in rows):
                return index
        raise ValueError(('输入设备' if direction == 'input' else '输出设备') + '不可用，请重新选择；不会自动切换到其他设备')

    def start(self):
        if self.closed:
            return
        if self.sd is None:
            import sounddevice
            self.sd = sounddevice
        rows = devices(self.sd)
        input_index = self._resolve(rows, 'input', self.input_device)
        self.output_index = self._resolve(rows, 'output', self.output_device)
        self.input = self.sd.RawInputStream(device=input_index, samplerate=16000,
            channels=1, dtype='int16', blocksize=640, callback=self._record,
            finished_callback=lambda: self._ended('麦克风'))
        self.input.start()

    def _ended(self, name):
        if not self.closed:
            self.error = name + '已断开或停止，请检查音频设备后重新开始通话'

    def _record(self, data, frames, timing, status):
        if self.closed:
            return
        if status:
            self.error = '麦克风数据溢出或设备异常，请检查设备后重新开始'
            return
        try:
            self.incoming.put_nowait(bytes(data))
        except queue.Full:
            self.error = '录音发送积压超过2秒，已停止以防延迟和内存增长'

    def read(self):
        if self.closed:
            return None
        try:
            return self.incoming.get_nowait()
        except queue.Empty:
            return None

    def check(self):
        if self.error:
            raise ValueError(self.error)

    def _render(self, target, frames, timing, status):
        with self.lock:
            count = min(len(target), len(self.buffer)) if not self.closed else 0
            target[:count] = bytes(self.buffer[:count])
            target[count:] = bytes(len(target) - count)
            del self.buffer[:count]
        # 单次启动下溢可能仅因系统调度，补零；非下溢错误由完成回调处理。
        if status and getattr(status, 'output_overflow', False):
            self.error = '播放设备异常，请重新开始通话'

    def play(self, rate, pcm):
        if self.closed or not pcm:
            return
        if self.rate is not None and self.rate != rate:
            raise ValueError('同一通话的输出采样率改变，请重新开始通话')
        if self.output is None:
            self.rate = rate
            self.output = self.sd.RawOutputStream(device=self.output_index, samplerate=rate,
                channels=1, dtype='int16', blocksize=0, latency='low', callback=self._render,
                finished_callback=lambda: self._ended('播放设备'))
            self.output.start()
        if self.volume != 100:
            import numpy as np
            pcm = (np.frombuffer(pcm, dtype='<i2').astype(np.float32) * (self.volume / 100)).astype('<i2').tobytes()
        with self.lock:
            if len(self.buffer) + len(pcm) > rate * 2 * 30:
                raise ValueError('播放积压超过30秒，已结束以防无限排队')
            if not self.closed:
                self.buffer.extend(pcm)

    def clear(self):
        with self.lock:
            self.buffer.clear()

    def close(self):
        self.closed = True
        self.clear()
        for stream in (self.input, self.output):
            if stream is not None:
                try:
                    stream.stop()
                except Exception:  # noqa: BLE001 -- 驱动清理边界，不把异常带回Qt。
                    logging.getLogger(__name__).debug('停止Live音频流时设备已不可用')
                finally:
                    try:
                        stream.close()
                    except Exception:  # noqa: BLE001 -- 即使stop失败仍尝试close。
                        logging.getLogger(__name__).debug('关闭Live音频流时设备已不可用')
        self.input = self.output = None
        while not self.incoming.empty():
            try:
                self.incoming.get_nowait()
            except queue.Empty:
                break
