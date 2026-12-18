"""右键菜单全面整合进统一互动小窗口，同时保留原 _build_context_menu 供兼容调用。"""
from PyQt6.QtGui import QAction


def install_menu(pet, controller):
    original_build = pet._build_context_menu
    original_show = pet._show_context_menu

    def build():
        menu = original_build()
        actions = menu.actions()
        keys = getattr(pet, 'shortcut_labels', {})
        inserted = False
        for index, action in enumerate(actions):
            text = action.text()
            for name, old in (('critique', 'Ctrl+F9'), ('voice', 'Ctrl+F1'), ('mute', 'Ctrl+F10'), ('outfit', 'Ctrl+F11')):
                if old in text and name in keys:
                    text = text.replace(old, keys[name] or '未绑定')
            action.setText(text)
            if '锐评' in text and not inserted:
                inserted = True
                key = keys.get('qa', 'Ctrl+Alt+Q')
                qa = QAction('📷 截图答疑' + (' (' + key + ')' if key else ''), menu)
                qa.triggered.connect(lambda _checked=False: controller.screenshot_qa.open())
                before = actions[index + 1] if index + 1 < len(actions) else None
                menu.insertAction(before, qa)
                desktop = QAction('🖱 操作桌面…', menu)
                desktop.triggered.connect(lambda _checked=False: getattr(
                    getattr(controller, 'desktop_control', None), 'open', lambda: None)())
                menu.insertAction(before, desktop)
                stop = QAction('停止桌面操作', menu)
                stop.triggered.connect(lambda _checked=False: getattr(
                    getattr(controller, 'desktop_control', None), 'stop', lambda: None)())
                menu.insertAction(before, stop)
                active = bool(getattr(getattr(controller, 'live_voice', None), 'busy', False))
                live = QAction('🎙 结束实时语音' if active else '🎙 开启实时语音', menu)
                live.triggered.connect(lambda _checked=False: getattr(
                    getattr(controller, 'live_voice', None), 'open', lambda: None)())
                menu.insertAction(before, live)
        theme = getattr(controller, 'theme_link', None)
        if theme is not None:
            panel_action = QAction('✦ 打开互动小窗口…', menu)
            panel_action.triggered.connect(lambda _checked=False: theme.controls.open_xiaoqi())
            menu.addAction(panel_action)
            shortcut = QAction('🎨 主题与IDE联动…', menu)
            def show_theme():
                controller.settings_win.tabs.setCurrentIndex(controller.settings_win.theme_tab)
                controller.settings_win.open_window()
            shortcut.triggered.connect(show_theme)
            menu.addAction(shortcut)
            theme.style_menu(menu)
        return menu

    def show_context_menu(pos):
        theme = getattr(controller, 'theme_link', None)
        if theme is not None and getattr(theme, 'controls', None) is not None:
            theme.controls.open_xiaoqi(pos)
            return
        original_show(pos)

    pet._build_context_menu = build
    pet._show_context_menu = show_context_menu
