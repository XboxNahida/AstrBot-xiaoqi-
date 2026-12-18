"""原版容器桥接离屏验证，使用内存假页面，不连接实际后端。"""
import time

from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication, QWidget


def javascript(panel, code):
    result = []
    panel.view.page().runJavaScript(code, result.append)
    until = time.monotonic() + 5
    while not result and time.monotonic() < until:
        QApplication.processEvents()
        time.sleep(.01)
    assert result
    return result[0]


def exercise_original_panel_bridge():
    import tempfile
    from pathlib import Path
    from types import SimpleNamespace

    import PyQt6.QtWebEngineCore as webcore

    from hakimi_interactions import InteractionStore
    from hakimi_panel_local import LocalPanelState

    errors = []
    class RecordingPage(webcore.QWebEnginePage):
        def javaScriptConsoleMessage(self, level, message, line, source):
            if level == self.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
                errors.append((message, line))
    webcore.QWebEnginePage = RecordingPage
    from ui.hakimi_panel import OriginalPanel
    app = QApplication.instance() or QApplication(['hakimi-panel-test'])
    panel = OriginalPanel(19829, '小七测试')
    pet = QWidget()
    calls = []
    panel.command_requested.connect(lambda *args: calls.append(args))
    try:
        assert panel.size().width() == 400 and panel.size().height() == 384
        assert panel.profile.isOffTheRecord()
        assert panel.view.page().isAudioMuted()
        panel.show()
        panel.view.setHtml('''<body><div class="qp-head"><span id="qp-name"></span></div>
<button class="qp-tab" data-tab="care">养成</button>
<script>window.sendPetCmd=(cmd,arg)=>window.lastCommand=[cmd,arg];</script></body>''',
                           panel.local_url())
        until = time.monotonic() + 5
        while not panel.ready and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert panel.ready
        assert javascript(panel, "document.getElementById('qp-name').textContent") == '小七测试'
        panel.command('feed', 'token')
        until = time.monotonic() + 3
        while not calls and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert calls == [('feed', 'token')]
        assert javascript(panel, 'typeof window.lastCommand') == 'undefined'
        panel.command('feed', 'matcha', notify=False)
        assert javascript(panel, 'typeof window.lastCommand') == 'undefined'
        assert calls == [('feed', 'token')]  # 快捷条已本地反馈时，网页不再重复计数/播动作。
        # 真正的本地原版六页面板，不使用假HTTP页面，不需要任何监听端口。
        calls.clear()
        temporary = tempfile.TemporaryDirectory()
        local_store = InteractionStore(Path(temporary.name) / 'interactions.json')
        panel.local_state = LocalPanelState(theme=SimpleNamespace(
            interactions=SimpleNamespace(store=local_store), cfg={}),
            path=Path(temporary.name) / 'panel.json')
        panel.backend_status(False)
        panel._sync_local(force=True)
        panel.reload()
        until = time.monotonic() + 10
        while not panel.ready and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert panel.ready and panel.view.url().isLocalFile()
        assert javascript(panel, 'typeof window.HAKIMI_I18N') == 'object'
        assert javascript(panel, 'document.querySelectorAll(".qp-tab").length') == 6
        assert javascript(panel, 'typeof renderQuickPanel') == 'function'
        assert javascript(panel, 'typeof __xiaoqiBridge') == 'object'
        for tab in ('care', 'play', 'eggs', 'wallpaper', 'shortcuts', 'settings'):
            javascript(panel, f"document.querySelector('.qp-tab[data-tab=\"{tab}\"]').click()")
            assert javascript(panel, 'activeTab') == tab
        panel.command('feed', 'token')
        until = time.monotonic() + 3
        while not calls and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert calls == [('feed', 'token')]
        javascript(panel, 'savePrefsPatch({soundEnabled:false,language:"zh-TW"})')
        until = time.monotonic() + 3
        while panel.local_state.data.get('language') != 'zh-TW' and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert panel.local_state.data['language'] == 'zh-TW'
        assert panel.local_state.data['soundEnabled'] is False
        # 密集网页成长写入不能重复加奖励或覆盖既有投喂记录。
        javascript(panel, 'mutateCare({coins:2});mutateCare({coins:3})')
        until = time.monotonic() + 3
        while panel.local_state.data['care'].get('starCoins') != 45 and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert panel.local_state.data['care']['starCoins'] == 45
        assert local_store.data['local_care']['starCoins'] == 45
        settings = []
        panel.native_requested.connect(settings.append)
        javascript(panel, 'document.querySelector(\'.qp-tab[data-tab="wallpaper"]\').click()')
        javascript(panel, 'document.querySelector(\'[data-preset="velvet"]\').click()')
        until = time.monotonic() + 3
        while not settings and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert settings == [{'type': 'setTheme', 'preset': 'velvet'}]
        assert panel.local_state.data['themePreset'] == 'velvet'
        assert len(calls) == 2 and calls[-1][0] == 'bubble', calls
        assert not any(url.startswith(('http:', 'https:', 'ws:')) for url in panel.requests.blocked)
        assert not errors, errors
        panel.backend_status(False)
        assert panel.ready
        panel.bridge.send('{"type":"panel","open":false}')
        assert not panel.isVisible()
        panel.bridge.send('{"type":"command","cmd":42}')
        assert len(calls) == 2  # 主题按钮按原版另有一条提示气泡，非法命令不能再新增。
        panel._sync_local(force=True)
        panel.reload()
        until = time.monotonic() + 5
        while not panel.ready and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert panel.ready
        assert javascript(panel, 'prefs.language') == 'zh-TW'
        assert javascript(panel, 'prefs.care.starCoins') == 45
        # 实际页面交易：库存/扣款由本地统一结算，不使用旧网页配饰扣款。
        javascript(panel, 'document.querySelector(\'.qp-tab[data-tab="care"]\').click()')
        assert javascript(panel, 'document.querySelectorAll("[data-buy]").length') == 5
        assert javascript(panel, 'document.querySelectorAll("[data-dynamic], [data-ai-limit]").length') == 0
        assert 'dynamicInteraction' not in panel.local_state.snapshot()
        javascript(panel, 'document.querySelector(\'[data-buy="star_soda"]\').click()')
        until = time.monotonic() + 3
        while local_store.data['local_care']['inventory']['star_soda'] != 1 and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert local_store.data['local_care']['starCoins'] == 21
        assert local_store.data['local_care']['inventory']['star_soda'] == 1
        javascript(panel, 'sendPetCmd("acc", "halo")')
        until = time.monotonic() + 1
        while time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert local_store.data['local_care']['starCoins'] == 21  # 买不起不能透支。
        assert 'halo' not in local_store.data['local_care']['unlockedAccessories']
        assert not any(cmd == 'acc' for cmd, arg in calls)
        # 后续领取回归使用原余额基线，不改变被测路径。
        local_store.update(local_care={**local_store.data['local_care'], 'starCoins': 45})
        panel._sync_local(force=True)
        # 真实故障：前天的领取标记 + 今天本体互动计数，不能合成“今天已领取”。
        from datetime import datetime, timedelta, timezone
        current = datetime.now(timezone(timedelta(hours=8))).date()
        today, yesterday = current.isoformat(), (current - timedelta(days=1)).isoformat()
        panel.local_state.data['care'].update(dailyDate=yesterday,
            dailyClaimed=['q_pat', 'q_feed', 'q_spec'])
        local_store.update(local_care=dict(local_store.data['local_care'], dailyDate=today,
            dailyPats=3, dailyFeeds=2, dailySpecial=1))
        before = dict(local_store.data['local_care'])
        panel._sync_local(force=True)
        javascript(panel, 'document.querySelector(\'.qp-tab[data-tab="care"]\').click()')
        assert javascript(panel, 'prefs.care.dailyClaimed') == []
        assert javascript(panel, 'document.querySelectorAll("[data-quest]").length') == 3
        for _ in range(4):
            panel._sync_local(force=True)
            javascript(panel, 'renderQuickPanel()')
        assert local_store.data['local_care'] == before, '渲染/轮询不能自动领取或增加奖励'
        # 只有显式点击才领取；第二次快速同名请求不重复增加币/经验。
        javascript(panel, 'document.querySelector(\'[data-quest="q_feed"]\').click();'
                          'sendPetCmd("claimQuest","q_feed")')
        until = time.monotonic() + 3
        while panel.local_state.data['care'].get('dailyClaimed') != ['q_feed'] and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert panel.local_state.data['care']['dailyClaimed'] == ['q_feed']
        assert local_store.data['local_care']['starCoins'] == before['starCoins'] + 20
        assert local_store.data['local_care']['exp'] == before['exp'] + 15
        assert javascript(panel, 'document.querySelectorAll("[data-quest]").length') == 2
        restored = LocalPanelState(theme=panel.local_state.theme, path=panel.local_state.path)
        assert restored.snapshot()['care']['dailyClaimed'] == ['q_feed']
        # 跨日后先互动一次，本体日期先更新，也不能把昨天标记带到新的一天。
        tomorrow = (current + timedelta(days=1)).isoformat()
        panel.local_state.today = lambda: tomorrow
        local_store.update(local_care=dict(local_store.data['local_care'], dailyDate=tomorrow,
            dailyPats=3, dailyFeeds=2, dailySpecial=1))
        javascript(panel, 'todayKey = () => ' + repr(tomorrow))
        daily_before = dict(local_store.data['local_care'])
        panel._sync_local(force=True)
        assert javascript(panel, 'prefs.care.dailyClaimed') == []
        assert javascript(panel, 'document.querySelectorAll("[data-quest]").length') == 3
        assert local_store.data['local_care'] == daily_before
        assert not errors, errors
        temporary.cleanup()
    finally:
        panel.dispose()
        pet.close()
        panel.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


def test_original_panel_bridge_close_commands_and_profile_isolation():
    import os
    import subprocess
    import sys

    from release_build import isolated_build_environment
    script = '''
from PyQt6.QtCore import QCoreApplication, Qt
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
from PyQt6.QtQuick import QQuickWindow, QSGRendererInterface
QQuickWindow.setGraphicsApi(QSGRendererInterface.GraphicsApi.Software)
from tests.test_hakimi_panel import exercise_original_panel_bridge
exercise_original_panel_bridge()
print('原版容器桥接通过')
'''
    env = dict(isolated_build_environment(), QT_QPA_PLATFORM='offscreen',
               QTWEBENGINE_DISABLE_SANDBOX='1',
               QTWEBENGINE_CHROMIUM_FLAGS='--disable-gpu --disable-gpu-compositing --disable-extensions')
    assert env['QT_QPA_PLATFORM'] == 'offscreen'
    result = subprocess.run([sys.executable, '-u', '-X', 'utf8', '-c', script],
                            cwd=os.getcwd(), env=env, capture_output=True, text=True,
                            encoding='utf-8', timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '原版容器桥接通过' in result.stdout
