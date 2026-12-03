"""只读事件证据感知；不截图、不监听输入内容、不扫描后台窗口。

窗口时长为首次观测时长下界，不是进程年龄或窗口真实创建时间。
标题接口不能通用验证保存、页面加载、AI生成或游戏结算。
"""
from __future__ import annotations

import ctypes
import hashlib
import math
import re
import sys
import uuid
from ctypes import wintypes

from event_config import SCENES

_XINPUT_PACKETS = {}


def _sample_gamepad():
    """读取控制器状态，不发送振动或模拟输入；连接本身不是活动。"""
    class Gamepad(ctypes.Structure):
        _fields_ = [('buttons', wintypes.WORD), ('left_trigger', ctypes.c_ubyte),
                    ('right_trigger', ctypes.c_ubyte), ('left_x', ctypes.c_short),
                    ('left_y', ctypes.c_short), ('right_x', ctypes.c_short),
                    ('right_y', ctypes.c_short)]

    class State(ctypes.Structure):
        _fields_ = [('packet', wintypes.DWORD), ('gamepad', Gamepad)]

    for name in ('xinput1_4.dll', 'xinput9_1_0.dll', 'xinput1_3.dll'):
        try:
            api = ctypes.WinDLL(name)
            get_state = api.XInputGetState
            get_state.argtypes = [wintypes.DWORD, ctypes.POINTER(State)]
            get_state.restype = wintypes.DWORD
            active = False
            for index in range(4):
                state = State()
                if get_state(index, ctypes.byref(state)) != 0:
                    _XINPUT_PACKETS.pop(index, None)
                    continue
                previous = _XINPUT_PACKETS.get(index)
                _XINPUT_PACKETS[index] = state.packet
                pad = state.gamepad
                active |= bool(pad.buttons or pad.left_trigger > 30 or pad.right_trigger > 30
                               or abs(pad.left_x) > 7849 or abs(pad.left_y) > 7849
                               or abs(pad.right_x) > 8689 or abs(pad.right_y) > 8689
                               or previous is not None and previous != state.packet)
            return active
        except (OSError, AttributeError):
            continue
    return False


def _window_identity(hwnd):
    if sys.platform != 'win32':
        return False, None
    try:
        api = ctypes.WinDLL('user32', use_last_error=True)
        api.IsWindow.argtypes = [wintypes.HWND]
        api.IsWindow.restype = wintypes.BOOL
        api.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        api.GetWindowThreadProcessId.restype = wintypes.DWORD
        pid = wintypes.DWORD()
        if not api.IsWindow(hwnd):
            return False, None
        api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return bool(pid.value), pid.value
    except (OSError, ValueError, TypeError):
        return False, None


def sample_activity():
    """仅获取最后输入间隔和输入桌面可用性；失败时不确认挂机。

    XInput仅比较活动状态，不读取/保存具体按键内容；不支持的控制器
    无法可靠识别，游戏/视频等场景仍保守排除挂机。
"""
    result = {'idle_seconds': None, 'input_tick': None, 'gamepad_active': False, 'desktop_available': False}
    if sys.platform != 'win32':
        return result
    try:
        api = ctypes.WinDLL('user32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        api.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        api.OpenInputDesktop.restype = wintypes.HANDLE
        api.CloseDesktop.argtypes = [wintypes.HANDLE]
        api.CloseDesktop.restype = wintypes.BOOL
        api.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        api.GetUserObjectInformationW.restype = wintypes.BOOL
        handle = api.OpenInputDesktop(0, False, 1)
        if not handle:
            return result
        try:
            name = ctypes.create_unicode_buffer(256)
            size = wintypes.DWORD()
            available = api.GetUserObjectInformationW(handle, 2, name, ctypes.sizeof(name), ctypes.byref(size))
            result['desktop_available'] = bool(available and name.value.casefold() == 'default')
        finally:
            api.CloseDesktop(handle)
        if not result['desktop_available']:
            return result
        result['gamepad_active'] = _sample_gamepad()

        class LastInput(ctypes.Structure):
            _fields_ = [('cbSize', wintypes.UINT), ('dwTime', wintypes.DWORD)]

        api.GetLastInputInfo.argtypes = [ctypes.POINTER(LastInput)]
        api.GetLastInputInfo.restype = wintypes.BOOL
        kernel.GetTickCount.argtypes = []
        kernel.GetTickCount.restype = wintypes.DWORD
        value = LastInput()
        value.cbSize = ctypes.sizeof(value)
        if api.GetLastInputInfo(ctypes.byref(value)):
            result['idle_seconds'] = ((kernel.GetTickCount() - value.dwTime) & 0xffffffff) / 1000
            result['input_tick'] = int(value.dwTime)
    except (OSError, ValueError, TypeError):
        pass
    return result


def _title(value):
    text = str(value or '').casefold().replace('*', '').replace('●', '')
    text = re.sub(r'\d+(?::\d+)+(?:\.\d+)?|\d+(?:\.\d+)?\s*%', '', text)
    # 数字独自跳动不是内容新证据；保留含字母的文件名/版本。
    text = re.sub(r'(?<!\w)\d+(?!\w)', '', text)
    return ' '.join(text.split())


class EventPerception:
    """证据变化即产生新事件；同一未变化证据不重复，不永久去重窗口。

    window_identity 可注入 (有效, PID)，生产默认验证 IsWindow/PID。
    foreground_programs 仅当前前台及近期观察到的最多5个前台程序，不输出后台清单。
    """

    def __init__(self, *, window_identity=None):
        self._identity = window_identity or _window_identity
        self._windows = {}
        self._last = None
        self._foreground = None
        self._foreground_at = 0.0
        self._baseline = None
        self._episode = uuid.uuid4().hex
        self._sequence = 0
        self._last_input = None
        self._last_input_tick = None
        self._recent = []
        self._media = None

    def observe(self, info: dict, now: float, *, idle_seconds: float | None = None,
                media: dict | None = None, gamepad_active: bool = False, input_tick: int | None = None) -> dict:
        own = bool(info.get('is_self'))
        current = dict(self._last if own and self._last else info)
        current['scene'] = current.get('scene') if current.get('scene') in SCENES else 'general'
        current.update(event_id=None, event_level='ordinary', event_reason='',
                       perception_status='仅可验证前台标题与媒体元数据；通用保存、生成完成和游戏结算检测不可用')
        process = str(current.get('process') or '').casefold()
        title = str(current.get('title') or '')
        if current['scene'] == 'general':
            if process in {'msedge.exe', 'chrome.exe', 'firefox.exe', 'brave.exe', 'opera.exe'}:
                current['scene'] = 'ai' if re.search(r'chatgpt|deepseek|claude|gemini|豆包|通义千问|kimi', title, re.IGNORECASE) else 'browser'
            elif process in {'winword.exe', 'excel.exe', 'powerpnt.exe', 'wps.exe', 'et.exe', 'wpp.exe', 'notepad.exe', 'acrord32.exe', 'sumatrapdf.exe'}:
                current['scene'] = 'text'
            elif process == 'explorer.exe':
                current['scene'] = 'desktop'
        hwnd = current.get('hwnd')
        valid, pid = self._identity(hwnd) if hwnd else (False, None)
        # 每轮核验已观测句柄；无全量窗口枚举。
        for old in list(self._windows):
            alive, owner = self._identity(old[0])
            if not alive or owner != old[2]:
                del self._windows[old]
        key = (hwnd, process, pid)
        duration = None
        if valid:
            self._windows.setdefault(key, now)
            duration = max(0.0, now - self._windows[key])
            if len(self._windows) > 64:
                del self._windows[next(iter(self._windows))]
        current['window_observed_seconds'] = duration
        current['window_valid'] = valid
        current['is_self'] = own
        if not own and valid and process and title:
            if self._foreground != key:
                self._foreground, self._foreground_at = key, now
            self._last = dict(info)
            item = {'process': process, 'title': title[:100]}
            self._recent = [item] + [x for x in self._recent if x != item][:4]
        current['foreground_seconds'] = max(0.0, now - self._foreground_at) if valid and self._foreground == key else None
        current['foreground_programs'] = [x.copy() for x in self._recent][:5]
        known = isinstance(idle_seconds, (int, float)) and not isinstance(idle_seconds, bool) and math.isfinite(idle_seconds) and idle_seconds >= 0
        current['idle_known'] = known
        current['user_active'] = bool(gamepad_active or (known and idle_seconds < 5))
        # 同一次系统输入在后续轮询中不重复累计；仅保留时间，不记录输入内容。
        last_input = now - idle_seconds if known else None
        current['input_changed'] = bool(last_input is not None and self._last_input is not None
                                        and last_input - self._last_input > .05)
        if type(input_tick) is int:
            current['input_changed'] = self._last_input_tick is not None and input_tick != self._last_input_tick
            self._last_input_tick = input_tick
        if last_input is not None:
            self._last_input = last_input
        current['gamepad_active'] = bool(gamepad_active)
        passive = current['scene'] in {'text', 'browser', 'video', 'game', 'ai'}
        playing = bool(media and media.get('playing'))
        current['media_playing'] = playing
        current['is_idle'] = bool(valid and known and idle_seconds >= 300 and not passive and not playing and not gamepad_active)
        if own or not valid or not process or not title:
            return current
        task = (process, _title(title), key)
        media_key = None
        if media:
            content = str(media.get('content_id') or media.get('title') or '')[:300]
            state = 'ended' if media.get('ended') or media.get('playback_status') == 'ended' else 'content'
            media_key = (content, state) if content else None
        evidence = (task, media_key if media_key is not None else self._media)
        if self._baseline is None:
            self._baseline = evidence
            self._media = media_key
        elif evidence != self._baseline:
            previous, self._baseline = self._baseline, evidence
            self._media = evidence[1]
            self._sequence += 1
            digest = hashlib.sha256(repr((self._episode, self._sequence, evidence)).encode('utf-8')).hexdigest()[:24]
            current['event_id'] = 'local:' + digest
            explicit = task[1] != previous[0][1] and re.search(r'测试失败|测试完成|编译失败|编译成功|生成失败|生成完成|播放结束|\b(?:failed|passed|completed|error)\b', title, re.IGNORECASE)
            current['event_level'] = 'strong' if explicit else 'boundary' if evidence[1] != previous[1] else 'ordinary'
            current['event_reason'] = '标题明确结果变化' if explicit else '媒体内容或播放结束边界' if evidence[1] != previous[1] else '前台任务证据变化'
        return current
