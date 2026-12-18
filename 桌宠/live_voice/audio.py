"""惰性打开PortAudio；录音/播放队列有界，音频仅驻留内存。"""
import hashlib
import logging
import queue
import threading
import time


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
    def __init__(self, *, input_device='', output_device='', volume=80, sd=None, clock=time.monotonic):
        self.sd = sd
        self.input_device, self.output_device, self.volume = input_device, output_device, volume
        self.input = self.output = None
        self.rate, self.output_index = None, None
        self.input_rate = self.output_rate = None
        self.input_resampler = self.output_resampler = None
        self.incoming = queue.Queue(maxsize=50)
        self.buffer = bytearray()
        self.lock = threading.RLock()
        self.closed, self.error = False, ''
        self.clock, self.last_record, self.last_render = clock, None, None
        self.muted = False
        self.stats = {'input_status': 0, 'output_status': 0, 'input_dropped': 0, 'output_dropped': 0}

    def _parameters(self, index, direction, preferred):
        device = self.sd.query_devices(index)
        host = self.sd.query_hostapis()[device['hostapi']]['name'].upper()
        high_latency = 'MME' in host or device['default_low_' + direction + '_latency'] >= .06
        check = getattr(self.sd, 'check_' + direction + '_settings')
        try:
            check(device=index, samplerate=preferred, channels=1, dtype='int16')
            rate = preferred
        except Exception:  # noqa: BLE001 -- 驱动能力查询只决定回退，不泄露驱动原文。
            rate = round(device['default_samplerate'])
        if high_latency:
            rate = round(device['default_samplerate'])
        check(device=index, samplerate=rate, channels=1, dtype='int16')
        latency = max(.09, float(device['default_high_' + direction + '_latency'])) if high_latency else 'high'
        return rate, latency

    @staticmethod
    def _converter(source, target):
        if source == target:
            return None
        import soxr
        return soxr.ResampleStream(source, target, 1, dtype='int16', quality='HQ')

    @staticmethod
    def _convert(pcm, converter):
        if converter is None:
            return pcm
        import numpy as np
        return converter.resample_chunk(np.frombuffer(pcm, dtype='<i2')).astype('<i2', copy=False).tobytes()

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
        try:
            self.input_rate, input_latency = self._parameters(input_index, 'input', 16000)
            self.output_rate, output_latency = self._parameters(self.output_index, 'output', 24000)
            self.input_resampler = self._converter(self.input_rate, 16000)
            self.rate = 24000
            self.output_resampler = self._converter(self.rate, self.output_rate)
            self.input = self.sd.RawInputStream(device=input_index, samplerate=self.input_rate,
                channels=1, dtype='int16', blocksize=0, latency=input_latency, callback=self._record,
                finished_callback=lambda: self._ended('麦克风'))
            self.output = self.sd.RawOutputStream(device=self.output_index, samplerate=self.output_rate,
                channels=1, dtype='int16', blocksize=0, latency=output_latency, callback=self._render,
                finished_callback=lambda: self._ended('播放设备'))
            self.last_record = self.last_render = self.clock()
            self.output.start()
            self.input.start()
        except Exception as exc:  # 开流失败始终清理双向资源，使用固定中文错误。
            self.close()
            raise ValueError('音频设备初始化失败，请检查设备占用、采样率或Windows权限') from exc

    def _ended(self, name):
        if not self.closed:
            self.error = name + '已断开或停止，请检查音频设备后重新开始通话'

    def _record(self, data, frames, timing, status):
        if self.closed:
            return
        self.last_record = self.clock()
        self._status('input', status)
        if self.muted:
            return
        try:
            self.incoming.put_nowait(bytes(data))
        except queue.Full:
            try:
                self.incoming.get_nowait()
                self.stats['input_dropped'] += 1
            except queue.Empty:
                pass
            self.incoming.put_nowait(bytes(data))

    def _status(self, direction, status):
        if status:
            key = direction + '_status'
            self.stats[key] += 1
            # 仅按2的幂节流记录计数，避免驱动抖动时日志反过来拖慢回调。
            if self.stats[key] & (self.stats[key] - 1) == 0:
                logging.getLogger(__name__).debug('Live %s状态提示累计%d次，继续运行', direction, self.stats[key])

    def read(self):
        if self.closed:
            return None
        try:
            pcm = self.incoming.get_nowait()
        except queue.Empty:
            return None
        with self.lock:
            return None if self.muted or self.closed else self._convert(pcm, self.input_resampler) or None

    def set_muted(self, muted):
        with self.lock:
            self.muted = bool(muted)
            self._drain_input()
            if self.input_resampler is not None:
                self.input_resampler.clear()

    def check(self):
        if self.error:
            raise ValueError(self.error)
        if self.closed:
            return
        for name, last in (('麦克风', self.last_record), ('播放设备', self.last_render)):
            if last is not None and self.clock() - last > 5:
                raise ValueError(name + '连续5秒无数据回调，请检查设备后重新开始通话')

    def _render(self, target, frames, timing, status):
        self.last_render = self.clock()
        self._status('output', status)
        with self.lock:
            count = min(len(target), len(self.buffer)) if not self.closed else 0
            target[:count] = bytes(self.buffer[:count])
            target[count:] = bytes(len(target) - count)
            del self.buffer[:count]

    def play(self, rate, pcm):
        if self.closed or not pcm:
            return
        if self.rate is not None and self.rate != rate:
            raise ValueError('同一通话的输出采样率改变，请重新开始通话')
        if self.output is None:
            return
        if self.rate != rate:
            self.rate = rate
            self.output_resampler = self._converter(rate, self.output_rate)
        with self.lock:
            pcm = self._convert(pcm, self.output_resampler)
            if self.volume != 100:
                import numpy as np
                pcm = (np.frombuffer(pcm, dtype='<i2').astype(np.float32) * (self.volume / 100)).astype('<i2').tobytes()
            if not self.closed:
                self.buffer.extend(pcm)
                excess = max(0, len(self.buffer) - self.output_rate * 2 * 30)
                if excess:
                    del self.buffer[:excess]
                    self.stats['output_dropped'] += excess // 2

    @property
    def playing(self):
        with self.lock:
            return bool(self.buffer)

    def finish_output(self):
        """轮次结束时送出滤波器尾部，防止最后几个音节滞留到下一轮。"""
        with self.lock:
            if self.closed or self.output_resampler is None:
                return
            import numpy as np
            tail = self.output_resampler.resample_chunk(np.empty(0, dtype=np.int16), last=True)
            self.output_resampler.clear()
            if self.volume != 100:
                tail = (tail.astype(np.float32) * (self.volume / 100)).astype('<i2')
            self.buffer.extend(tail.astype('<i2', copy=False).tobytes())

    def clear(self):
        with self.lock:
            self.buffer.clear()
            if self.output_resampler is not None:
                self.output_resampler.clear()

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
        self._drain_input()

    def _drain_input(self):
        while True:
            try:
                self.incoming.get_nowait()
            except queue.Empty:
                break
