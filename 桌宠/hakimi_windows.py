"""定位可见且未被遮挡的 Antigravity IDE 窗口客户区并映射为 Qt 逻辑坐标，支持稳定停靠与拖回吸附。"""
import ctypes
import math
import os
import sys
from ctypes import wintypes

from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QApplication

DWMWA_CLOAKED = 14
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def composer_position(body, client, pet_width, pet_height, pct, *, anchor_y=None):
    values = [body.get(key) for key in ('relLeft', 'relTop', 'relRight', 'relBottom')]
    if not body.get('visible') or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        return None
    left, top, right, bottom = values
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        return None
    # 停靠视图传入真实手部裁剪线；旧调用保留原锚点兼容。
    if anchor_y is None:
        anchor_y = pet_height - max(12, round(pet_height * 0.17))
    x = round(client.x() + (left + (right - left) * pct / 100) * client.width() - pet_width / 2)
    y = round(client.y() + top * client.height() - anchor_y)
    return x, y


def _process_name_for_hwnd(user, hwnd):
    pid = wintypes.DWORD(0)
    user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return '', 0
    if pid.value == os.getpid():
        return '__self__', pid.value
    try:
        import psutil
        try:
            return psutil.Process(pid.value).name().lower(), pid.value
        except psutil.Error:
            pass
    except (ImportError, OSError, ValueError):
        pass
    # Win32 兜底：无 psutil 或权限受限时直接查询进程镜像名。
    try:
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if handle:
            try:
                buf = ctypes.create_unicode_buffer(512)
                size = wintypes.DWORD(len(buf))
                if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    return os.path.basename(buf.value).lower(), pid.value
            finally:
                kernel.CloseHandle(handle)
    except OSError:
        pass
    return '', pid.value


def _is_cloaked(dwm, hwnd):
    if dwm is None:
        return False
    cloaked = wintypes.DWORD(0)
    try:
        res = dwm.DwmGetWindowAttribute(
            hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return res == 0 and cloaked.value != 0
    except OSError:
        return False


def _anchor_point(rect, origin, composer_rect=None, perch_pct=18):
    cw = max(1, rect.right - rect.left)
    ch = max(1, rect.bottom - rect.top)
    if isinstance(composer_rect, dict):
        vals = [composer_rect.get(k) for k in ('relLeft', 'relTop', 'relRight', 'relBottom')]
        if all(not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v) for v in vals):
            left, top, right, _bottom = vals
            if 0 <= left < right <= 1 and 0 <= top <= 1:
                px = round(origin.x + (left + (right - left) * perch_pct / 100.0) * cw)
                py = round(origin.y + max(0.0, top - 0.03) * ch)
                return px, py
    return origin.x + cw // 2, origin.y + int(ch * 0.88)


def _find_ide_hwnd(user, composer_rect=None, perch_pct=18):
    """寻找可见且输入框区域未被上层外部窗口遮挡的 Antigravity 主窗口。"""
    fg = user.GetForegroundWindow()

    try:
        dwm = ctypes.WinDLL('dwmapi', use_last_error=True)
    except OSError:
        dwm = None

    top_windows = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd) or _is_cloaked(dwm, hwnd):
            return True
        name, _ = _process_name_for_hwnd(user, hwnd)
        win_rect = wintypes.RECT()
        if not user.GetWindowRect(hwnd, ctypes.byref(win_rect)):
            return True
        ex_style = user.GetWindowLongW(hwnd, GWL_EXSTYLE)
        owner = user.GetWindow(hwnd, GW_OWNER)
        title = ctypes.create_unicode_buffer(512)
        user.GetWindowTextW(hwnd, title, len(title))
        top_windows.append((hwnd, name, owner, ex_style, win_rect, title.value.strip()))
        return True

    user.EnumWindows(EnumWindowsProc(callback), 0)

    # 挑选最佳 Antigravity 主窗口：无 owner、客户区 >= 300x200，面积最大者。
    ide_idx = -1
    ide_hwnd = None
    ide_area = 0
    for idx, (hwnd, name, owner, ex_style, wr, title) in enumerate(top_windows):
        if ('antigravity' not in name or owner or ex_style & WS_EX_TOOLWINDOW or not title
                or title.lower().startswith(('devtools', 'developer tools', 'settings', '设置'))):
            continue
        crect = wintypes.RECT()
        if user.GetClientRect(hwnd, ctypes.byref(crect)) and crect.right > 300 and crect.bottom > 200:
            area = crect.right * crect.bottom
            if hwnd == fg or (ide_hwnd != fg and area > ide_area):
                ide_area = area
                ide_hwnd = hwnd
                ide_idx = idx
    if not ide_hwnd:
        return None

    # 停靠区域覆盖比例取代单点：小浮窗盖住锚点不代表IDE整体不可见。
    crect, origin = wintypes.RECT(), wintypes.POINT()
    if not user.GetClientRect(ide_hwnd, ctypes.byref(crect)) or not user.ClientToScreen(ide_hwnd, ctypes.byref(origin)):
        return None
    ax, ay = _anchor_point(crect, origin, composer_rect, perch_pct)
    width, height = max(200, crect.right // 5), max(140, round(crect.bottom * .18))
    zone = QRect(round(ax - width / 2), round(ay - height * .75), width, height)

    for hwnd, name, _owner, ex_style, wr, title in top_windows[:ide_idx]:
        if name == '__self__' or 'antigravity' in name or name in ('textinputhost.exe', 'nvidia overlay.exe'):
            continue
        if ex_style & WS_EX_TRANSPARENT:
            continue
        if name == 'loop-companion.exe' or title in ('哈基米桌宠', '哈基米挂件'):
            continue
        if ex_style & WS_EX_TOOLWINDOW and not title:
            continue
        w = wr.right - wr.left
        h = wr.bottom - wr.top
        if w < 120 or h < 80:
            continue
        # 透明输入法/系统浮动工具提示层通常较小或无实际标题，大面积工具窗才视为遮挡
        if (ex_style & WS_EX_TOOLWINDOW) and w * h < 400 * 300:
            continue
        overlap = zone.intersected(QRect(wr.left, wr.top, w, h))
        if overlap.width() * overlap.height() >= zone.width() * zone.height() * .6:
            return None
    return ide_hwnd


def composer_snap_pct(body, client, pet_width, pet_height, pet_x, pet_y, *, anchor_y=None):
    """若角色松手位置靠近输入框上沿吸附区，返回新的横向停靠百分比 (6..94)，否则返回 None。"""
    if not isinstance(body, dict) or client is None or not body.get('visible'):
        return None
    values = [body.get(key) for key in ('relLeft', 'relTop', 'relRight', 'relBottom')]
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        return None
    left, top, right, _bottom = values
    if not (0 <= left < right <= 1 and 0 <= top <= 1):
        return None
    comp_left = client.x() + left * client.width()
    comp_right = client.x() + right * client.width()
    comp_w = comp_right - comp_left
    if comp_w <= 20:
        return None
    point = composer_position(body, client, pet_width, pet_height, 50, anchor_y=anchor_y)
    if point is None:
        return None
    comp_y = client.y() + top * client.height()
    pet_cx = pet_x + pet_width / 2.0
    # 手扶锚点或全身中下段与上沿吸附带相交，兼容从全身态拖回的视觉位置。
    hand_y = pet_y + (anchor_y if anchor_y is not None else pet_height * .83)
    body_near = pet_y + pet_height * .35 <= comp_y + 70 and pet_y + pet_height >= comp_y - 70
    if (comp_left - 60 <= pet_cx <= comp_right + 60) and (abs(hand_y - comp_y) <= 110 or body_near):
        raw = (pet_cx - comp_left) / comp_w * 100.0
        return max(6, min(94, round(raw)))
    return None


def foreground_ide(composer_rect=None, perch_pct=18):
    if sys.platform != 'win32':
        return None
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.GetForegroundWindow.restype = wintypes.HWND
    user.IsIconic.argtypes = [wintypes.HWND]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user.GetWindow.restype = wintypes.HWND
    user.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user.GetWindowLongW.restype = wintypes.LONG
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user.MonitorFromWindow.restype = wintypes.HANDLE

    class MonitorInfo(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT), ('work', wintypes.RECT),
                    ('flags', wintypes.DWORD), ('device', wintypes.WCHAR * 32)]

    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
    context = getattr(user, 'SetThreadDpiAwarenessContext', None)
    if context:
        context.argtypes, context.restype = [ctypes.c_void_p], ctypes.c_void_p
    previous = context(ctypes.c_void_p(-4)) if context else None
    try:
        handle = _find_ide_hwnd(user, composer_rect=composer_rect, perch_pct=perch_pct)
        if not handle:
            return None
        rect, origin = wintypes.RECT(), wintypes.POINT()
        monitor = MonitorInfo()
        monitor.size = ctypes.sizeof(monitor)
        if (user.IsIconic(handle) or not user.GetClientRect(handle, ctypes.byref(rect))
                or not user.ClientToScreen(handle, ctypes.byref(origin))
                or not user.GetMonitorInfoW(user.MonitorFromWindow(handle, 2), ctypes.byref(monitor))):
            return None
        screen = next((s for s in QApplication.screens()
                       if s.name().upper().replace('\\\\.\\', '') == monitor.device.upper().replace('\\\\.\\', '')),
                      QApplication.primaryScreen())
        if screen is None:
            return None
        area = screen.geometry()
        mw = monitor.monitor.right - monitor.monitor.left
        mh = monitor.monitor.bottom - monitor.monitor.top
        if mw <= 0 or mh <= 0:
            return None
        sx = area.width() / mw
        sy = area.height() / mh
        return QRect(round(area.x() + (origin.x - monitor.monitor.left) * sx),
                     round(area.y() + (origin.y - monitor.monitor.top) * sy),
                     round(rect.right * sx), round(rect.bottom * sy))
    finally:
        if context and previous:
            context(previous)
