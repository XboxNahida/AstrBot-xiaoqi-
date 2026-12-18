"""DELUX接收器Windows HID只读适配；不写入设备，不依赖官方软件。

协议依据：coderlife-book/delux-m900-pro-battery（MIT），1D57:FA65广播帧。
Windows按collection拆分，选择usage page 0x0A的5字节电量通道。
"""
import ctypes as c
import sys
from ctypes import wintypes as w


class FrameFilter:
    def __init__(self):
        self.hundred_since = None

    def feed(self, data, now):
        if len(data) != 5 or data[:3] != b'\x03\x30\x40' or data[3] not in (1, 2, 3) or data[4] > 100:
            return None
        state, battery = data[3:5]
        if state == 2 and battery != 100:
            return None
        if state == 1 and battery == 100:
            if self.hundred_since is None:
                self.hundred_since = now
            if now - self.hundred_since < 3:
                return None
        else:
            self.hundred_since = None
        return {'battery': None if state == 3 else battery, 'charging': state in (2, 3), 'full': state == 2}


class _Guid(c.Structure):
    _fields_ = [('a', w.DWORD), ('b', w.WORD), ('d', w.WORD), ('e', c.c_ubyte * 8)]


class _Interface(c.Structure):
    _fields_ = [('cb', w.DWORD), ('guid', _Guid), ('flags', w.DWORD), ('reserved', c.c_size_t)]


class _Caps(c.Structure):
    _fields_ = [('usage', w.USHORT), ('page', w.USHORT), ('input', w.USHORT),
                ('output', w.USHORT), ('feature', w.USHORT), ('rest', c.c_ubyte * 54)]


class _Overlapped(c.Structure):
    _fields_ = [('internal', c.c_size_t), ('high', c.c_size_t), ('offset', w.DWORD),
                ('offsethigh', w.DWORD), ('event', w.HANDLE)]


class WindowsBatteryReader:
    """句柄只在所属后台线程使用；read最多等待750ms，可及时关闭。"""
    def __init__(self):
        if sys.platform != 'win32':
            raise OSError('当前外设适配仅支持Windows')
        self.kernel = c.WinDLL('kernel32', use_last_error=True)
        self.setup = c.WinDLL('setupapi', use_last_error=True)
        self.hid = c.WinDLL('hid', use_last_error=True)
        self.handle = None
        self._declare()
        paths = self._paths()
        for path in paths:
            handle = self.kernel.CreateFileW(path, getattr(self, 'access', 0x80000000), 3, None, 3, 0x40000000, None)
            if handle != w.HANDLE(-1).value:
                self.handle = handle
                break
        if self.handle is None:
            raise OSError('未找到匹配的外设电量接口；请检查连接或设备占用')

    def _declare(self):
        k, s, h = self.kernel, self.setup, self.hid
        s.SetupDiGetClassDevsW.argtypes = [c.POINTER(_Guid), w.LPCWSTR, w.HWND, w.DWORD]
        s.SetupDiGetClassDevsW.restype = w.HANDLE
        s.SetupDiEnumDeviceInterfaces.argtypes = [w.HANDLE, c.c_void_p, c.POINTER(_Guid), w.DWORD, c.POINTER(_Interface)]
        s.SetupDiGetDeviceInterfaceDetailW.argtypes = [w.HANDLE, c.POINTER(_Interface), c.c_void_p,
                                                    w.DWORD, c.POINTER(w.DWORD), c.c_void_p]
        s.SetupDiDestroyDeviceInfoList.argtypes = [w.HANDLE]
        k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
        k.CreateFileW.restype = w.HANDLE
        k.CloseHandle.argtypes = [w.HANDLE]
        h.HidD_GetHidGuid.argtypes = [c.POINTER(_Guid)]
        h.HidD_GetPreparsedData.argtypes = [w.HANDLE, c.POINTER(c.c_void_p)]
        h.HidP_GetCaps.argtypes = [c.c_void_p, c.POINTER(_Caps)]
        h.HidD_FreePreparsedData.argtypes = [c.c_void_p]
        k.CreateEventW.argtypes = [c.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR]
        k.CreateEventW.restype = w.HANDLE
        k.ReadFile.argtypes = [w.HANDLE, c.c_void_p, w.DWORD, c.POINTER(w.DWORD), c.POINTER(_Overlapped)]
        k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        k.GetOverlappedResult.argtypes = [w.HANDLE, c.POINTER(_Overlapped), c.POINTER(w.DWORD), w.BOOL]
        k.CancelIoEx.argtypes = [w.HANDLE, c.POINTER(_Overlapped)]

    def _paths(self):
        guid = _Guid()
        self.hid.HidD_GetHidGuid(c.byref(guid))
        devices = self.setup.SetupDiGetClassDevsW(c.byref(guid), None, None, 18)
        if devices == w.HANDLE(-1).value:
            raise OSError('Windows无法枚举HID设备')
        paths = []
        try:
            for index in range(512):
                interface = _Interface()
                interface.cb = c.sizeof(_Interface)
                if not self.setup.SetupDiEnumDeviceInterfaces(devices, None, c.byref(guid), index, c.byref(interface)):
                    break
                size = w.DWORD()
                self.setup.SetupDiGetDeviceInterfaceDetailW(devices, c.byref(interface), None, 0, c.byref(size), None)
                if size.value < 8 or size.value > 65536:
                    continue
                buf = c.create_string_buffer(size.value)
                c.cast(buf, c.POINTER(w.DWORD))[0] = 8 if c.sizeof(c.c_void_p) == 8 else 6
                if not self.setup.SetupDiGetDeviceInterfaceDetailW(devices, c.byref(interface), buf, size, None, None):
                    continue
                path = c.wstring_at(c.addressof(buf) + 4)
                if getattr(self, 'vid_pid', 'vid_1d57&pid_fa65') not in path.lower():
                    continue
                handle = self.kernel.CreateFileW(path, 0, 3, None, 3, 0, None)
                if handle == w.HANDLE(-1).value:
                    continue
                try:
                    prep = c.c_void_p()
                    if self.hid.HidD_GetPreparsedData(handle, c.byref(prep)):
                        try:
                            caps = _Caps()
                            success = self.hid.HidP_GetCaps(prep, c.byref(caps)) == 0x00110000
                            if success and self._matches_caps(caps):
                                paths.append(path)
                        finally:
                            self.hid.HidD_FreePreparsedData(prep)
                finally:
                    self.kernel.CloseHandle(handle)
        finally:
            self.setup.SetupDiDestroyDeviceInfoList(devices)
        return paths

    def _matches_caps(self, caps):
        return caps.page == 0x0A and caps.usage == 0 and caps.input == 5

    def read(self):
        if self.handle is None:
            raise OSError('设备已关闭')
        event = self.kernel.CreateEventW(None, True, False, None)
        if not event:
            raise OSError('无法创建HID读取事件')
        over = _Overlapped()
        over.event = event
        size = getattr(self, 'read_size', 5)
        buf, count = c.create_string_buffer(size), w.DWORD()
        pending = False
        try:
            ok = self.kernel.ReadFile(self.handle, buf, size, c.byref(count), c.byref(over))
            if not ok:
                if c.get_last_error() != 997:
                    raise OSError('外设连接已中断')
                pending = True
                if self.kernel.WaitForSingleObject(event, getattr(self, 'timeout_ms', 750)) != 0:
                    return None
                ok = self.kernel.GetOverlappedResult(self.handle, c.byref(over), c.byref(count), False)
                pending = not ok
            if not ok:
                raise OSError('未能读取外设状态')
            return bytes(buf[:count.value])
        finally:
            if pending:
                self.kernel.CancelIoEx(self.handle, c.byref(over))
                # 必须等取消完成再释放OVERLAPPED/缓冲区，防止后台写已释放内存。
                self.kernel.GetOverlappedResult(self.handle, c.byref(over), c.byref(count), True)
            self.kernel.CloseHandle(event)

    def close(self):
        if self.handle is not None:
            self.kernel.CloseHandle(self.handle)
            self.handle = None
