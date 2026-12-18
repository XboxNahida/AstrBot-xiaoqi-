"""键盘厂商HID电量查询和Windows蓝牙电量属性；不启动设备驱动软件。"""
import ctypes as c
import sys
import uuid
from ctypes import wintypes as w

from peripheral_hid import WindowsBatteryReader, _Guid, _Overlapped


def keyboard_report():
    frame = bytearray(20)
    frame[:2] = b'\x13\x4a'
    frame[-1] = sum(frame[:-1]) & 0xff
    return bytes(frame)


def parse_keyboard_frame(frame):
    if (len(frame) != 20 or frame[0] != 0x13 or frame[1] & 0x7f != 0x4a
            or sum(frame[:19]) & 0xff != frame[19] or not 1 <= frame[5] <= 100):
        return None
    charging = frame[6] == 0x10
    return {'battery': frame[5], 'charging': charging, 'full': charging and frame[5] == 100,
            'charging_supported': True, 'battery_trusted_while_charging': True}


class WindowsKeyboardReader(WindowsBatteryReader):
    vid_pid = 'vid_3554&pid_fa09'
    access, read_size, timeout_ms = 0xc0000000, 20, 250

    def _matches_caps(self, caps):
        return caps.page == 0xff02 and caps.usage == 2 and caps.input == 20 and caps.output == 20

    def _declare(self):
        super()._declare()
        self.kernel.WriteFile.argtypes = [w.HANDLE, c.c_void_p, w.DWORD, c.POINTER(w.DWORD),
                                         c.POINTER(_Overlapped)]

    def _write_query(self):
        event = self.kernel.CreateEventW(None, True, False, None)
        if not event:
            raise OSError('无法创建键盘查询事件')
        over, count = _Overlapped(), w.DWORD()
        over.event = event
        data = c.create_string_buffer(keyboard_report(), 20)
        pending = False
        try:
            ok = self.kernel.WriteFile(self.handle, data, 20, c.byref(count), c.byref(over))
            if not ok:
                if c.get_last_error() != 997:
                    raise OSError('键盘电量查询发送失败')
                pending = True
                if self.kernel.WaitForSingleObject(event, self.timeout_ms) != 0:
                    return False
                ok = self.kernel.GetOverlappedResult(self.handle, c.byref(over), c.byref(count), False)
                pending = not ok
            if not ok or count.value != 20:
                raise OSError('键盘电量查询未完整发送')
            return True
        finally:
            if pending:
                self.kernel.CancelIoEx(self.handle, c.byref(over))
                self.kernel.GetOverlappedResult(self.handle, c.byref(over), c.byref(count), True)
            self.kernel.CloseHandle(event)

    def read(self):
        if self.handle is None:
            raise OSError('键盘电量接口已关闭')
        if not self._write_query():
            return None
        # 专用collection可能存在无关/旧帧；有限读取，不占普通键盘输入通道。
        for _ in range(3):
            frame = super().read()
            if frame is None:
                break
            parsed = parse_keyboard_frame(frame)
            if parsed is not None:
                return parsed
        return None


class _DeviceInfo(c.Structure):
    _fields_ = [('cbSize', w.DWORD), ('ClassGuid', _Guid), ('DevInst', w.DWORD), ('Reserved', c.c_size_t)]


class _PropertyKey(c.Structure):
    _fields_ = [('fmtid', _Guid), ('pid', w.DWORD)]


class _BluetoothSearch(c.Structure):
    _fields_ = [('size', w.DWORD), ('authenticated', w.BOOL), ('remembered', w.BOOL),
               ('unknown', w.BOOL), ('connected', w.BOOL), ('inquiry', w.BOOL),
               ('timeout', c.c_ubyte), ('radio', w.HANDLE)]


class _BluetoothInfo(c.Structure):
    _fields_ = [('size', w.DWORD), ('address', c.c_ulonglong), ('device_class', w.ULONG),
               ('connected', w.BOOL), ('remembered', w.BOOL), ('authenticated', w.BOOL),
               ('last_seen', w.WORD * 8), ('last_used', w.WORD * 8), ('name', w.WCHAR * 248)]


def guid(value):
    return _Guid.from_buffer_copy(uuid.UUID(value).bytes_le)


def matches_headset(instance, name):
    instance = instance.upper()
    return (instance.startswith('BTHENUM\\{0000111E-0000-1000-8000-00805F9B34FB}')
            and ('K02S PRO' in name.upper() or '50C0F0BB02E4' in instance))


def parse_bluetooth_battery(kind, data):
    # DEVPROP_TYPE_BYTE/UINT8仅一个字节，属性不可读绝不能当作0%。
    if kind == 0x03 and len(data) == 1 and data[0] <= 100:
        return {'battery': data[0], 'charging': None, 'full': False, 'charging_supported': False}
    return None


class WindowsHeadsetReader:
    """只枚举在线设备并读取蓝牙属性；不探测音频端点、不更改2.4G音频。"""
    def __init__(self):
        if sys.platform != 'win32':
            raise OSError('蓝牙电量读取仅支持Windows')
        self.setup = c.WinDLL('setupapi', use_last_error=True)
        self.cfgmgr = c.WinDLL('cfgmgr32', use_last_error=True)
        self.bluetooth = c.WinDLL('BluetoothApis', use_last_error=True)
        self.bluetooth.BluetoothFindFirstDevice.argtypes = [c.POINTER(_BluetoothSearch), c.POINTER(_BluetoothInfo)]
        self.bluetooth.BluetoothFindFirstDevice.restype = w.HANDLE
        self.bluetooth.BluetoothFindNextDevice.argtypes = [w.HANDLE, c.POINTER(_BluetoothInfo)]
        self.bluetooth.BluetoothFindDeviceClose.argtypes = [w.HANDLE]
        self.cfgmgr.CM_Get_DevNode_Status.argtypes = [c.POINTER(w.DWORD), c.POINTER(w.DWORD), w.DWORD, w.DWORD]
        self.cfgmgr.CM_Get_DevNode_Status.restype = w.DWORD
        s = self.setup
        s.SetupDiGetClassDevsW.argtypes = [c.POINTER(_Guid), w.LPCWSTR, w.HWND, w.DWORD]
        s.SetupDiGetClassDevsW.restype = w.HANDLE
        s.SetupDiEnumDeviceInfo.argtypes = [w.HANDLE, w.DWORD, c.POINTER(_DeviceInfo)]
        s.SetupDiGetDeviceInstanceIdW.argtypes = [w.HANDLE, c.POINTER(_DeviceInfo), w.LPWSTR,
                                                w.DWORD, c.POINTER(w.DWORD)]
        s.SetupDiGetDeviceRegistryPropertyW.argtypes = [w.HANDLE, c.POINTER(_DeviceInfo), w.DWORD,
            c.POINTER(w.DWORD), c.c_void_p, w.DWORD, c.POINTER(w.DWORD)]
        s.SetupDiGetDevicePropertyW.argtypes = [w.HANDLE, c.POINTER(_DeviceInfo), c.POINTER(_PropertyKey),
            c.POINTER(w.DWORD), c.c_void_p, w.DWORD, c.POINTER(w.DWORD), w.DWORD]
        s.SetupDiDestroyDeviceInfoList.argtypes = [w.HANDLE]

    def _name(self, devices, info):
        for prop in (12, 0):  # SPDRP_FRIENDLYNAME, SPDRP_DEVICEDESC
            buf, kind = c.create_unicode_buffer(1024), w.DWORD()
            if self.setup.SetupDiGetDeviceRegistryPropertyW(devices, c.byref(info), prop, c.byref(kind),
                    buf, c.sizeof(buf), None):
                return buf.value
        return ''

    def _is_online(self, info):
        status, problem = w.DWORD(), w.DWORD()
        result = self.cfgmgr.CM_Get_DevNode_Status(c.byref(status), c.byref(problem), info.DevInst, 0)
        return result == 0 and bool(status.value & 0x8) and not bool(status.value & 0x400)

    def _connected_headsets(self):
        # PnP服务启动/电量属性存在并不代表链路在线。查询系统当前连接标志，不发起蓝牙搜索。
        search, info = _BluetoothSearch(), _BluetoothInfo()
        search.size, search.connected, search.inquiry = c.sizeof(search), True, False
        info.size = c.sizeof(info)
        handle = self.bluetooth.BluetoothFindFirstDevice(c.byref(search), c.byref(info))
        if not handle:
            return set()
        found = set()
        try:
            while True:
                if info.connected and ('K02S PRO' in info.name.upper() or info.address == 0x50c0f0bb02e4):
                    found.add(f'{info.address:012X}')
                info.size = c.sizeof(info)
                if not self.bluetooth.BluetoothFindNextDevice(handle, c.byref(info)):
                    break
        finally:
            self.bluetooth.BluetoothFindDeviceClose(handle)
        return found

    def read(self):
        s = self.setup
        devices = s.SetupDiGetClassDevsW(None, 'BTHENUM', None, 6)  # PRESENT | ALLCLASSES
        if devices == w.HANDLE(-1).value:
            raise OSError('Windows无法读取蓝牙设备列表')
        try:
            connected = None
            for index in range(1024):
                info = _DeviceInfo()
                info.cbSize = c.sizeof(info)
                if not s.SetupDiEnumDeviceInfo(devices, index, c.byref(info)):
                    break
                instance = c.create_unicode_buffer(2048)
                if not s.SetupDiGetDeviceInstanceIdW(devices, c.byref(info), instance, len(instance), None):
                    continue
                if not matches_headset(instance.value, self._name(devices, info)):
                    continue
                if not self._is_online(info):
                    continue  # 缓存节点/已停用服务不能冒充蓝牙仍在线。
                if connected is None:
                    connected = self._connected_headsets()
                # 此接入对应用户指定耳机；仅有配对记录/缓存PnP服务时必须隐藏。
                if not connected:
                    continue
                key = _PropertyKey(guid('104ea319-6ee2-4701-bd47-8ddbf425bbe5'), 2)
                buf, kind, length = (c.c_ubyte * 16)(), w.DWORD(), w.DWORD()
                if s.SetupDiGetDevicePropertyW(devices, c.byref(info), c.byref(key), c.byref(kind),
                        buf, c.sizeof(buf), c.byref(length), 0):
                    parsed = parse_bluetooth_battery(kind.value, bytes(buf[:length.value]))
                    if parsed is not None:
                        return parsed
        finally:
            s.SetupDiDestroyDeviceInfoList(devices)
        return None

    def close(self):
        pass  # 每次查询的设备列表都已在finally释放。
