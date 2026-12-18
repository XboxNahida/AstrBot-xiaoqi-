"""假Win32窗口栈验证，不枚举/切换用户真实窗口。"""
import hakimi_windows as windows


class Windows:
    def __init__(self, rows, foreground):
        self.rows = {r['id']: r for r in rows}
        self.foreground = foreground

    def GetForegroundWindow(self):
        return self.foreground

    def IsIconic(self, hwnd):
        return self.rows[hwnd].get('minimized', False)

    def IsWindowVisible(self, hwnd):
        return True

    def EnumWindows(self, callback, param):
        for hwnd in self.rows:
            callback(hwnd, param)

    def GetClientRect(self, hwnd, ptr):
        r = self.rows[hwnd]['rect']
        ptr._obj.left, ptr._obj.top, ptr._obj.right, ptr._obj.bottom = 0, 0, r[2] - r[0], r[3] - r[1]
        return True

    def GetWindowRect(self, hwnd, ptr):
        ptr._obj.left, ptr._obj.top, ptr._obj.right, ptr._obj.bottom = self.rows[hwnd]['rect']
        return True

    def ClientToScreen(self, hwnd, ptr):
        ptr._obj.x, ptr._obj.y = self.rows[hwnd]['rect'][:2]
        return True

    def GetWindowLongW(self, hwnd, index):
        return self.rows[hwnd].get('style', 0)

    def GetWindow(self, hwnd, flag):
        return self.rows[hwnd].get('owner', 0)

    def GetWindowTextW(self, hwnd, buf, length):
        buf.value = self.rows[hwnd]['title']
        return len(buf.value)


MAIN = {'id': 1, 'name': 'antigravity.exe', 'title': '工作区 — Antigravity', 'rect': (0, 0, 1000, 800)}
BODY = {'visible': True, 'relLeft': .1, 'relTop': .8, 'relRight': .9, 'relBottom': .95}


def find(monkeypatch, rows, foreground=1):
    user = Windows(rows, foreground)
    monkeypatch.setattr(windows, '_process_name_for_hwnd', lambda u, h: (u.rows[h]['name'], h))
    monkeypatch.setattr(windows, '_is_cloaked', lambda *args: False)
    return windows._find_ide_hwnd(user, BODY, 50)


def test_devtools_foreground_is_not_used_as_ide(monkeypatch):
    tools = dict(MAIN, id=2, title='DevTools - Antigravity', rect=(0, 0, 600, 500))
    assert find(monkeypatch, [tools, MAIN], foreground=2) == 1


def test_small_overlay_covering_anchor_is_not_major_occlusion(monkeypatch):
    overlay = {'id': 2, 'name': 'overlay.exe', 'title': '浮窗', 'rect': (435, 570, 565, 660)}
    assert find(monkeypatch, [overlay, MAIN], foreground=2) == 1


def test_large_normal_window_covering_perch_blocks_docking(monkeypatch):
    cover = {'id': 2, 'name': 'editor.exe', 'title': '编辑器', 'rect': (0, 0, 1000, 800)}
    assert find(monkeypatch, [cover, MAIN], foreground=2) is None


def test_tool_overlay_and_legacy_pet_do_not_block(monkeypatch):
    tool = {'id': 2, 'name': 'overlay.exe', 'title': '', 'rect': (200, 300, 800, 800),
            'style': windows.WS_EX_TOOLWINDOW}
    legacy = {'id': 3, 'name': 'loop-companion.exe', 'title': '哈基米桌宠', 'rect': (200, 300, 800, 800)}
    assert find(monkeypatch, [tool, legacy, MAIN], foreground=2) == 1


def test_foreground_valid_main_wins_and_minimized_is_rejected(monkeypatch):
    second = dict(MAIN, id=2, title='另一工作区 — Antigravity', rect=(1000, 0, 1800, 600))
    assert find(monkeypatch, [second, MAIN], foreground=2) == 2
    assert find(monkeypatch, [dict(MAIN, minimized=True)]) is None
