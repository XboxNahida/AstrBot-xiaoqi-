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

    def query_devices(self):
        return [{'name': '耳机麦克风', 'hostapi': 0, 'max_input_channels': 1, 'max_output_channels': 0},
                {'name': '耳机', 'hostapi': 0, 'max_input_channels': 0, 'max_output_channels': 2}]

    def query_hostapis(self):
        return [{'name': 'WASAPI'}]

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


def test_input_overflow_and_output_bound_are_explicit():
    from live_voice.audio import AudioIO
    sd = FakeSD()
    audio = AudioIO(sd=sd)
    audio.start()
    for _ in range(60):
        sd.streams[0].kwargs['callback'](bytes(1280), 640, None, None)
    with pytest.raises(ValueError, match='积压'):
        audio.check()
    audio.close()
    audio = AudioIO(sd=sd)
    audio.start()
    with pytest.raises(ValueError, match='积压'):
        audio.play(24000, bytes(24000 * 2 * 31))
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
    assert len(sd.streams) == 1
