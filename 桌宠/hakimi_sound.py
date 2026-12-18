"""原版音符离线PCM与可选互动音效；离屏不枚举或打开音频设备。

来源：pet-window.html:2019-2110，playTone/PURR_SCALE/synthPlay。
保留频率、起音时间、15ms线性起音、指数衰减与滑音、波形及泛音。
离线采用44.1kHz单声道16位PCM；三角波用Nyquist以下奇次谐波重建，
浏览器音频设备的重采样/振荡器滤波与Qt后端不同，不能宣称逐采样相同。
"""

import io
import logging
import math
import os
import tempfile
import time
import wave
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QStandardPaths, QUrl
from PyQt6.QtGui import QGuiApplication

from app_paths import ASSETS_DIR

LOG = logging.getLogger(__name__)
ALIASES = {
    "meow": "nya",
    "purr": "purrNote",
    "softPurr": "purrNote",
    "rub": "palm",
    "tickle": "nya",
    "bell": "alert",
}
FILES = frozenset({"alert", "bonk", "hiss", "land", "nom", "nya", "palm"})
SYNTHS = frozenset(
    {
        "purrNote",
        "musicBoxMelody",
        "starChime",
        "zeroGWoosh",
        "radarPing",
        "alarmSiren",
        "twinStarChord",
        "prismHarp",
        "konamiFanfare",
        "dizzyWhirl",
    }
)
PURR_SCALE = (523.25, 587.33, 659.25, 783.99, 880.0, 1046.5)


@dataclass(frozen=True)
class Tone:
    freq: float
    start: float
    duration: float
    gain: float = 0.075
    wave: str = "sine"
    freq_end: float | None = None


def tone_sequence(name, index=0):
    """仅移植当前手势及三连抓捕实际使用的9种合成音。"""
    if name == "dizzyWhirl":
        return (Tone(620, 0, .22, .055, 'sine', 390),
                Tone(540, .20, .24, .055, 'sine', 320),
                Tone(460, .42, .28, .05, 'sine', 260))
    if name == "purrNote":
        freq = PURR_SCALE[abs(int(index)) % len(PURR_SCALE)]
        return (
            Tone(freq, 0, 0.22, 0.045),
            Tone(freq * 2, 0.01, 0.16, 0.018, "triangle"),
        )
    if name == "musicBoxMelody":
        melody = (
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
        )
        return tuple(
            tone
            for freq, start in melody
            for tone in (
                Tone(freq, start, 0.45, 0.05),
                Tone(freq * 2, start, 0.25, 0.016, "triangle"),
            )
        )
    if name == "starChime":
        return (
            Tone(1318.5, 0, 0.26, 0.06),
            Tone(1975.5, 0.06, 0.32, 0.05, "triangle"),
            Tone(2637.0, 0.12, 0.42, 0.045),
        )
    if name == "zeroGWoosh":
        return (
            Tone(280, 0, 0.75, 0.06, "sine", 880),
            Tone(523.25, 0.18, 0.9, 0.045, "triangle"),
            Tone(783.99, 0.30, 0.95, 0.045),
            Tone(1174.66, 0.42, 1.0, 0.04),
        )
    if name == "twinStarChord":
        return (
            Tone(523.25, 0, 0.8, 0.055),
            Tone(783.99, 0.08, 0.85, 0.055, "triangle"),
            Tone(1046.5, 0.16, 0.95, 0.05),
            Tone(1567.98, 0.24, 1.0, 0.04),
        )
    if name == "radarPing":
        return (
            Tone(1480, 0, 0.18, 0.05, "sine", 1960),
            Tone(1480, 0.26, 0.22, 0.045, "sine", 2100),
        )
    if name == "alarmSiren":
        return (
            Tone(880, 0, 0.14, 0.055, "triangle", 620),
            Tone(940, 0.18, 0.16, 0.055, "triangle", 640),
        )
    if name == "prismHarp":
        return tuple(
            Tone(freq, i * 0.048, 0.36, 0.042)
            for i, freq in enumerate(
                (523.25, 587.33, 659.25, 783.99, 880.0, 1046.5, 1318.5, 1567.98)
            )
        )
    if name == "konamiFanfare":
        notes = (523.25, 659.25, 783.99, 987.77, 1046.5, 783.99, 1318.5, 1567.98)
        return tuple(
            Tone(
                freq,
                i * 0.075,
                0.55 if i == 7 else 0.18,
                0.055,
                "triangle" if i % 2 else "sine",
            )
            for i, freq in enumerate(notes)
        )
    raise ValueError("不支持的哈基米合成音效")


@lru_cache(maxsize=24)
def synthesize_wav(name, index=0):
    """纯离线函数：无Qt音频依赖，无设备访问，无随机数。"""
    tones = tone_sequence(name, index)
    rate = 44100
    length = math.ceil(max(t.start + t.duration + 0.02 for t in tones) * rate)
    mixed = np.zeros(length, dtype=np.float64)
    rendered = {}
    for tone in tones:
        start = round(tone.start * rate)
        count = math.ceil((tone.duration + 0.02) * rate)
        stop = min(length, start + count)
        key = tone.freq, tone.duration, tone.gain, tone.wave, tone.freq_end
        if key in rendered:
            mixed[start:stop] += rendered[key][: stop - start]
            continue
        sweep = (
            math.log(tone.freq_end / tone.freq) / tone.duration
            if tone.freq_end
            else 0.0
        )
        decay = math.log(0.0001 / tone.gain) / (tone.duration - 0.015)
        maximum = max(tone.freq, tone.freq_end or tone.freq)
        harmonics = (
            [
                (n, (1 if (n - 1) // 2 % 2 == 0 else -1) * 8 / (math.pi**2 * n * n))
                for n in range(1, math.ceil(rate / (2 * maximum)), 2)
            ]
            if tone.wave == "triangle"
            else ()
        )
        at = np.arange(count, dtype=np.float64) / rate
        gain = np.where(
            at < 0.015,
            0.0001 + (tone.gain - 0.0001) * at / 0.015,
            np.where(
                at < tone.duration, tone.gain * np.exp(decay * (at - 0.015)), 0.0001
            ),
        )
        elapsed = np.minimum(at, tone.duration)
        phase = (
            2 * math.pi * tone.freq * np.expm1(sweep * elapsed) / sweep
            if sweep
            else 2 * math.pi * tone.freq * elapsed
        )
        phase += (
            2
            * math.pi
            * (tone.freq_end or tone.freq)
            * np.maximum(0.0, at - tone.duration)
        )
        oscillator = (
            sum(weight * np.sin(n * phase) for n, weight in harmonics)
            if harmonics
            else np.sin(phase)
        )
        rendered[key] = oscillator * gain
        mixed[start:stop] += rendered[key][: stop - start]
    samples = np.rint(np.clip(mixed, -1.0, 1.0) * 32767).astype("<i2")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(samples.tobytes())
    return output.getvalue()


def cache_wav(name, index=0, cache_dir=None):
    # index仅对六阶呼噜有效，归一化避免无限生成缓存文件。
    index = abs(int(index)) % len(PURR_SCALE) if name == "purrNote" else 0
    if name not in SYNTHS:
        raise ValueError("不支持的哈基米合成音效")
    root = Path(
        cache_dir
        or QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.CacheLocation
        )
        or tempfile.gettempdir()
    )
    root = root / "hakimi-synth-v1"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{name}-{index}.wav"
    if path.is_file():
        return path
    data = synthesize_wav(name, index)
    # 并发生成时原子替换；不修改原版素材或安装目录。
    with tempfile.NamedTemporaryFile(dir=root, suffix=".tmp", delete=False) as temp:
        temporary = Path(temp.name)
        try:
            temp.write(data)
            temp.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return path


class InteractionSound:
    def __init__(
        self,
        parent,
        enabled,
        volume=None,
        *,
        effect_factory=None,
        device_available=None,
        platform=None,
        cache_dir=None,
    ):
        self.parent, self.enabled = parent, enabled
        self.volume = volume or (lambda: 0.4)
        self.player = None
        self.last_at = -float("inf")
        self.closed = False
        self.effects = []
        self._voice_until = {}
        self.effect_factory = effect_factory or self._effect
        self.device_available = device_available or self._device_available
        self.platform = platform or QGuiApplication.platformName
        self.cache_dir = cache_dir

    @staticmethod
    def _effect(parent):
        from PyQt6.QtMultimedia import QSoundEffect

        return QSoundEffect(parent)

    @staticmethod
    def _device_available():
        from PyQt6.QtMultimedia import QMediaDevices

        return not QMediaDevices.defaultAudioOutput().isNull()

    def play(self, name, index=0):
        try:
            if (
                self.closed
                or not self.enabled()
                or self.platform() in ("offscreen", "minimal")
                or not self.device_available()
            ):
                return False
            names = name if isinstance(name, (tuple, list)) else (name,)
            played = False
            for item in names:
                item = ALIASES.get(item, item)
                if item not in FILES and item not in SYNTHS:
                    continue
                path = (
                    Path(ASSETS_DIR) / "hakimi_fx" / "sounds" / (item + ".wav")
                    if item in FILES
                    else cache_wav(item, index, self.cache_dir)
                )
                if not path.is_file():
                    continue
                with wave.open(str(path), "rb") as wav:
                    duration = wav.getnframes() / wav.getframerate()
                now = time.monotonic()
                effect = next(
                    (
                        effect
                        for effect in self.effects
                        if now >= self._voice_until.get(effect, 0.0)
                        and not effect.isPlaying()
                    ),
                    None,
                )
                if effect is None:
                    if len(self.effects) >= 8:
                        effect = self.effects.pop(0)
                        effect.stop()
                    else:
                        effect = self.effect_factory(self.parent)
                    self.effects.append(effect)
                self.player = effect
                # 原版解码WAV通过0.28 gain；playTone直接输出其原始gain。
                effect.setVolume(
                    max(0.0, min(1.0, float(self.volume())))
                    * (0.28 if item in FILES else 1.0)
                )
                effect.setSource(QUrl.fromLocalFile(str(path)))
                # Loading期间isPlaying可能仍为False；预留声部防止叠音换掉source。
                self._voice_until[effect] = now + duration + 0.1
                effect.play()
                played = True
            if played:
                self.last_at = time.monotonic()
            return played
        except (
            RuntimeError,
            OSError,
            ValueError,
            TypeError,
            ImportError,
            wave.Error,
            EOFError,
        ):
            LOG.debug("互动音效不可用，已跳过", exc_info=True)
            return False

    def stop(self):
        for effect in self.effects:
            effect.stop()
        self._voice_until.clear()

    def close(self):
        self.closed = True
        self.stop()
        for effect in self.effects:
            effect.deleteLater()
        self.effects.clear()
        self.player = None
