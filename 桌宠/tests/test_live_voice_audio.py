"""模拟PortAudio，验证有界队列、打断、采样率和设备释放。"""
from types import SimpleNamespace

import pytest


class FakeStream:
    def __init__(self, **kwargs):
        self.kwargs, self.closed, self.started = kwargs, False, False

    def start(self):
        self.started = True

    def stop(self):
        pass

    def close(self):
        self.closed = True


class FakeSD:
    default = SimpleNamespace(device=(0, 1))

    def __init__(self):
        self.streams = []
        self.host = 'WASAPI'
        self.rate, self.latency = 48000, .01
        self.unsupported = set()

    def query_devices(self, index=None):
        rows = [{'name': '耳机麦克风', 'hostapi': 0, 'max_input_channels': 1, 'max_output_channels': 0},
                {'name': '耳机', 'hostapi': 0, 'max_input_channels': 0, 'max_output_channels': 2}]
        for row in rows:
            row.update(default_samplerate=self.rate, default_high_input_latency=self.latency,
                       default_high_output_latency=self.latency, default_low_input_latency=self.latency,
                       default_low_output_latency=self.latency)
        return rows if index is None else rows[index]

    def check_input_settings(self, **kwargs):
        if kwargs['samplerate'] in self.unsupported:
            raise ValueError('unsupported')

    check_output_settings = check_input_settings

    def query_hostapis(self):
        return [{'name': self.host}]

    def RawInputStream(self, **kw):
        stream = FakeStream(**kw)
        self.streams.append(stream)
        return stream

    RawOutputStream = RawInputStream


def test_pcm_playback_interrupt_volume_and_close():
    from live_voice.audio import AudioIO
    sd = FakeSD()
    audio = AudioIO(sd=sd, volume=50)
    audio.start()
    assert sd.streams[0].kwargs['samplerate'] == 16000
    sd.streams[0].kwargs['callback'](b'\x01\x00' * 640, 640, None, None)
    assert audio.read() == b'\x01\x00' * 640
    audio.play(24000, b'\x10\x00' * 100)
    output = sd.streams[1]
    assert output.kwargs['samplerate'] == 24000
    target = bytearray(20)
    output.kwargs['callback'](target, 10, None, None)
    assert target == b'\x08\x00' * 10
    audio.clear()
    output.kwargs['callback'](target, 10, None, None)
    assert target == bytes(20)
    audio.close()
    assert all(s.closed for s in sd.streams)
    assert audio.read() is None


def test_input_overflow_drops_old_frames_and_keeps_latest():
    from live_voice.audio import AudioIO
    sd = FakeSD()
    audio = AudioIO(sd=sd)
    audio.start()
    for n in range(60):
        sd.streams[0].kwargs['callback'](bytes([n, 0]) * 640, 640, None,
            SimpleNamespace(input_overflow=True))
    audio.check()
    assert audio.incoming.qsize() == 50
    assert audio.read() == bytes([10, 0]) * 640
    assert audio.stats['input_status'] == 60 and audio.stats['input_dropped'] == 10
    audio.close()
    audio = AudioIO(sd=sd)
    audio.start()
    audio.play(24000, bytes(24000 * 2 * 31))
    audio.check()
    assert len(audio.buffer) <= 24000 * 2 * 30
    assert audio.stats['output_dropped'] > 0
    audio.close()


def test_selected_device_disappears_no_fallback():
    from live_voice.audio import AudioIO, devices
    sd = FakeSD()
    selected = devices(sd)[0]['id']
    audio = AudioIO(sd=sd, input_device=selected, output_device='missing')
    with pytest.raises(ValueError, match='输出设备'):
        audio.start()
    assert not sd.streams


def test_late_audio_after_close_is_discarded():
    from live_voice.audio import AudioIO
    sd = FakeSD()
    audio = AudioIO(sd=sd)
    audio.start()
    audio.close()
    audio.play(24000, bytes(100))
    assert len(sd.streams) == 2


def test_output_prepared_before_first_reply_and_status_is_nonfatal():
    from live_voice.audio import AudioIO
    sd = FakeSD()
    audio = AudioIO(sd=sd)
    audio.start()
    assert len(sd.streams) == 2 and all(s.started for s in sd.streams)
    output = sd.streams[1]
    output.kwargs['callback'](bytearray(40), 20, None, SimpleNamespace(output_underflow=True))
    audio.check()
    assert audio.stats['output_status'] == 1
    audio.close()
    output.kwargs['finished_callback']()
    assert not audio.error


@pytest.mark.parametrize('native', [44100, 48000])
def test_mme_native_rate_streaming_resampling(native):
    import numpy as np

    from live_voice.audio import AudioIO
    sd = FakeSD()
    sd.host, sd.rate, sd.latency = 'MME', native, .09
    audio = AudioIO(sd=sd, volume=100)
    audio.start()
    assert all(s.kwargs['samplerate'] == native for s in sd.streams)
    assert all(s.kwargs['blocksize'] == 0 and s.kwargs['latency'] >= .09 for s in sd.streams)
    signal = (12000 * np.sin(np.arange(native) * 2 * np.pi * 1000 / native)).astype('<i2')
    chunks = []
    for samples in np.array_split(signal, 40):
        audio._record(samples.tobytes(), len(samples), None, None)
        chunks.append(audio.read() or b'')
    pcm = np.frombuffer(b''.join(chunks), dtype='<i2')
    assert 15000 < len(pcm) <= 16000
    # 1kHz音调不能因原生采样率播放/发送错误而变速。
    frequency = np.argmax(abs(np.fft.rfft(pcm[1000:9000]))) * 16000 / 8000
    assert abs(frequency - 1000) < 3
    for chunk in np.array_split(np.arange(24000, dtype='<i2'), 30):
        audio.play(24000, chunk.tobytes())
    assert (native - 2000) * 2 < len(audio.buffer) <= native * 2
    audio.close()


def test_unsupported_rates_fall_back_and_partial_start_failure_closes_streams():
    from live_voice.audio import AudioIO
    sd = FakeSD()
    sd.unsupported = {16000, 24000}
    audio = AudioIO(sd=sd)
    audio.start()
    assert all(s.kwargs['samplerate'] == 48000 for s in sd.streams)
    audio.close()
    sd = FakeSD()
    def broken(**kwargs):
        raise RuntimeError('private driver detail')
    sd.RawOutputStream = broken
    audio = AudioIO(sd=sd)
    with pytest.raises(ValueError, match='音频设备') as caught:
        audio.start()
    assert 'private' not in str(caught.value) and sd.streams[0].closed


def test_stream_death_and_sustained_stall_are_fatal_but_idle_playback_is_not():
    from live_voice.audio import AudioIO
    now = [100.0]
    audio = AudioIO(sd=FakeSD(), clock=lambda: now[0])
    audio.start()
    now[0] += 4
    audio.check()
    now[0] += 2
    with pytest.raises(ValueError, match='麦克风.*无数据'):
        audio.check()
    audio.close()
    audio = AudioIO(sd=FakeSD())
    audio.start()
    audio.input.kwargs['finished_callback']()
    with pytest.raises(ValueError, match='麦克风.*停止'):
        audio.check()
    audio.close()


def test_mute_discards_captured_backlog_and_unmute_only_sends_fresh_audio():
    from live_voice.audio import AudioIO
    audio = AudioIO(sd=FakeSD())
    audio.start()
    audio._record(bytes(1280), 640, None, None)
    audio.set_muted(True)
    audio._record(bytes(1280), 640, None, None)
    assert audio.read() is None
    audio.set_muted(False)
    assert audio.read() is None
    audio._record(b'\x01\x00' * 640, 640, None, None)
    assert audio.read() == b'\x01\x00' * 640
    audio.close()


def test_native_resampling_is_continuous_and_suppresses_aliasing():
    import numpy as np

    from live_voice.audio import AudioIO
    def convert(samples, pieces):
        converter = AudioIO._converter(48000, 16000)
        return np.frombuffer(b''.join(AudioIO._convert(part.tobytes(), converter)
                                     for part in np.array_split(samples, pieces)), dtype='<i2')
    base = np.arange(48000) * 2 * np.pi / 48000
    speech = (12000 * np.sin(base * 1000)).astype('<i2')
    continuous, split = convert(speech, 1), convert(speech, 47)
    # libsoxr量化到int16时带抖动，两次独立流允许少数最低有效位差异。
    assert len(continuous) == len(split)
    assert np.max(abs(continuous.astype(int) - split.astype(int))) <= 3
    aliased = convert((12000 * np.sin(base * 12000)).astype('<i2'), 47)
    assert np.sqrt(np.mean(aliased[1000:].astype(float) ** 2)) < 50


def test_output_watchdog_only_fails_after_sustained_missing_callbacks():
    from live_voice.audio import AudioIO
    now = [100.0]
    audio = AudioIO(sd=FakeSD(), clock=lambda: now[0])
    audio.start()
    now[0] += 6
    audio._record(bytes(1280), 640, None, None)
    with pytest.raises(ValueError, match='播放设备.*无数据'):
        audio.check()
    audio.close()


def test_output_resampler_tail_is_flushed_and_interrupt_drops_filter_history():
    import numpy as np

    from live_voice.audio import AudioIO
    sd = FakeSD()
    sd.host, sd.latency = 'MME', .09
    audio = AudioIO(sd=sd)
    audio.start()
    audio.play(24000, np.full(2400, 1000, dtype='<i2').tobytes())
    audio.finish_output()
    assert len(audio.buffer) == 4800 * 2
    audio.clear()
    audio.play(24000, bytes(2400 * 2))
    audio.finish_output()
    assert np.max(abs(np.frombuffer(audio.buffer, dtype='<i2'))) <= 2
    audio.close()
