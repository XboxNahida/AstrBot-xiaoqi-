"""只验证原版合成参数、离线PCM与替身播放，不打开音频设备。"""

import io
import math
import wave
from array import array

import pytest

import hakimi_sound as sound


def decode(data):
    with wave.open(io.BytesIO(data), "rb") as wav:
        params = wav.getparams()
        samples = array("h", wav.readframes(wav.getnframes()))
    return params, samples


def sequence(name, index=0):
    assert hasattr(sound, "tone_sequence"), "缺少原版WebAudio音符合成"
    return sound.tone_sequence(name, index)


def test_purr_scale_and_original_two_harmonics():
    scale = (523.25, 587.33, 659.25, 783.99, 880.0, 1046.5)
    for i, freq in enumerate(scale):
        tones = sequence("purrNote", i)
        assert [(t.freq, t.start, t.duration, t.gain, t.wave) for t in tones] == [
            (freq, 0, 0.22, 0.045, "sine"),
            (freq * 2, 0.01, 0.16, 0.018, "triangle"),
        ]
    assert sequence("purrNote", -7) == sequence("purrNote", 1)


def test_musicbox_twelve_notes_keep_original_timing_and_harmonics():
    original = [
        (783.99, 0),
        (659.25, 0.30),
        (783.99, 0.60),
        (1046.5, 0.92),
        (880.0, 1.32),
        (783.99, 1.66),
        (659.25, 1.98),
        (587.33, 2.30),
        (659.25, 2.66),
        (783.99, 2.98),
        (880.0, 3.30),
        (1046.5, 3.66),
    ]
    tones = sequence("musicBoxMelody")
    assert len(tones) == 24
    for i, (freq, start) in enumerate(original):
        assert (
            tones[i * 2].freq,
            tones[i * 2].start,
            tones[i * 2].duration,
            tones[i * 2].gain,
            tones[i * 2].wave,
        ) == (freq, start, 0.45, 0.05, "sine")
        assert (
            tones[i * 2 + 1].freq,
            tones[i * 2 + 1].start,
            tones[i * 2 + 1].duration,
            tones[i * 2 + 1].gain,
            tones[i * 2 + 1].wave,
        ) == (freq * 2, start, 0.25, 0.016, "triangle")


@pytest.mark.parametrize(
    "name,count,last_end",
    [
        ("starChime", 3, 0.56),
        ("zeroGWoosh", 4, 1.44),
        ("radarPing", 2, 0.50),
        ("alarmSiren", 2, 0.36),
        ("twinStarChord", 4, 1.26),
        ("prismHarp", 8, 0.716),
        ("konamiFanfare", 8, 1.095),
    ],
)
def test_current_gestures_and_wand_reward_keep_original_lengths(name, count, last_end):
    tones = sequence(name)
    assert len(tones) == count
    assert max(t.start + t.duration + 0.02 for t in tones) == pytest.approx(last_end)


def test_pcm_has_expected_pitch_envelope_and_safe_int16_samples():
    sequence("purrNote")
    params, samples = decode(sound.synthesize_wav("purrNote", 0))
    assert (params.nchannels, params.sampwidth, params.framerate) == (1, 2, 44100)
    assert len(samples) == math.ceil(0.24 * 44100)
    assert samples[0] == 0
    assert 500 < max(map(abs, samples)) < 32767

    def energy(start, end):
        segment = samples[int(start * 44100) : int(end * 44100)]
        return sum(v * v for v in segment) / len(segment)

    assert energy(0.02, 0.04) > energy(0.20, 0.22) * 100

    # 取基音相关幅值，验证非静音、且没有把呼噜仍替换成猫叫WAV。
    def projection(freq):
        return abs(
            sum(
                v * math.sin(2 * math.pi * freq * i / 44100)
                for i, v in enumerate(samples[:4410])
            )
        )

    assert projection(523.25) > projection(700) * 5
    assert sound.synthesize_wav("purrNote", 0) != sound.synthesize_wav("purrNote", 1)


def test_offline_wav_cache_reuses_exact_bytes(tmp_path):
    sequence("musicBoxMelody")
    path = sound.cache_wav("musicBoxMelody", 0, tmp_path)
    stamp = path.stat().st_mtime_ns
    assert path.read_bytes() == sound.synthesize_wav("musicBoxMelody")
    assert sound.cache_wav("musicBoxMelody", 0, tmp_path) == path
    assert path.stat().st_mtime_ns == stamp
    params, samples = decode(path.read_bytes())
    assert params.nframes == math.ceil(4.13 * 44100)
    assert max(map(abs, samples)) < 32767


class FakeEffect:
    def __init__(self):
        self.plays, self.stops, self.deleted = 0, 0, False
        self.url, self.volume = None, None

    def stop(self):
        self.stops += 1

    def isPlaying(self):
        return self.plays > self.stops

    def setVolume(self, volume):
        self.volume = volume

    def setSource(self, url):
        self.url = url

    def play(self):
        self.plays += 1

    def deleteLater(self):
        self.deleted = True


def player(tmp_path, **kwargs):
    effects = []

    def factory(parent):
        effect = FakeEffect()
        effects.append(effect)
        return effect

    instance = sound.InteractionSound(
        None,
        kwargs.pop("enabled", lambda: True),
        effect_factory=factory,
        device_available=kwargs.pop("device_available", lambda: True),
        platform=kwargs.pop("platform", lambda: "test-no-device"),
        cache_dir=tmp_path,
        **kwargs,
    )
    return instance, effects


def test_disabled_offscreen_and_missing_device_never_create_player(tmp_path):
    sequence("purrNote")
    for kwargs in (
        {"enabled": lambda: False},
        {"platform": lambda: "offscreen"},
        {"device_available": lambda: False},
    ):
        instance, effects = player(tmp_path, **kwargs)
        assert not instance.play("purrNote", index=2)
        assert effects == []
        instance.close()
    assert list(tmp_path.iterdir()) == []


def test_index_is_forwarded_and_notes_can_overlap_without_truncation(tmp_path):
    sequence("purrNote")
    instance, effects = player(tmp_path)
    assert instance.play("purrNote", index=2)
    assert instance.play("musicBoxMelody")
    assert len(effects) == 2
    assert effects[0].stops == 0
    assert effects[0].url.toLocalFile() != effects[1].url.toLocalFile()
    instance.stop()
    assert all(effect.stops == 1 for effect in effects)
    instance.close()
    assert all(effect.deleted for effect in effects)
    assert not instance.play("purrNote")


def test_seven_original_wavs_and_capture_chime_pair_use_local_sources(tmp_path):
    sequence("starChime")
    instance, effects = player(tmp_path, volume=lambda: 0.5)
    assert instance.play(("palm", "starChime"))
    assert len(effects) == 2
    assert effects[0].url.toLocalFile().endswith("palm.wav")
    assert effects[0].volume == pytest.approx(0.5 * 0.28)
    assert effects[1].volume == 0.5
    assert sound.FILES == {"alert", "bonk", "hiss", "land", "nom", "nya", "palm"}
    assert not instance.play("unsupported-noise")
    instance.close()


def test_device_or_cache_failure_is_safe(tmp_path):
    sequence("purrNote")
    instance, effects = player(tmp_path)
    instance.effect_factory = lambda parent: (_ for _ in ()).throw(
        RuntimeError("无设备")
    )
    assert not instance.play("purrNote")
    assert effects == []
    instance.close()


def test_loading_effect_is_not_reused_by_simultaneous_capture_chime(tmp_path):
    instance, effects = player(tmp_path)

    def loading_factory(parent):
        effect = FakeEffect()
        effect.isPlaying = lambda: False  # QSoundEffect处于异步Loading，尚未开始播放。
        effects.append(effect)
        return effect

    instance.effect_factory = loading_factory
    assert instance.play(("palm", "starChime"))
    assert len(effects) == 2
    instance.close()


def test_corrupted_generated_cache_safely_skips_audio(tmp_path):
    path = sound.cache_wav("purrNote", 0, tmp_path)
    path.write_bytes(b"invalid")
    instance, _effects = player(tmp_path)
    assert not instance.play("purrNote")
    instance.close()
