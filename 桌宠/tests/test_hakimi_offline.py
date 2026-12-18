"""互动页离线/上线与迟到回调：仅回环探活、离屏假网页。"""
import time
from types import SimpleNamespace

from PyQt6.QtWidgets import QApplication, QWidget

from ui.hakimi_panel import OriginalPanel


def wait_for(predicate):
    until = time.monotonic() + 2
    while not predicate() and time.monotonic() < until:
        QApplication.processEvents()
        time.sleep(.01)
    assert predicate()


def fake_web(panel):
    view = QWidget(panel.web_container)
    view.url = lambda: panel.local_url()
    view.page = lambda: SimpleNamespace(runJavaScript=lambda *args: None)
    view.loads = []
    view.load = view.loads.append
    view.stop = lambda: None
    view.setUrl = lambda url: None
    panel.view = view
    panel._web_layout.addWidget(view)
    return view


def test_failed_web_is_hidden_behind_chinese_guidance(monkeypatch):
    app = QApplication.instance() or QApplication([])
    panel = OriginalPanel(19829, defer_web=True)
    view = fake_web(panel)
    monkeypatch.setattr(panel, 'reload', lambda: None)
    try:
        panel.switch_mode('original')
        panel.show()
        app.processEvents()
        panel._loaded(False)
        assert panel.error.isVisible()
        assert not view.isVisible()
        panel._loaded(True)
        assert view.isVisible() and not panel.error.isVisible()
    finally:
        panel.dispose()


def test_local_page_loads_without_backend_and_survives_disconnect(monkeypatch):
    app = QApplication.instance() or QApplication([])
    panel = OriginalPanel(19829, defer_web=True)
    monkeypatch.setattr(panel, '_ensure_web', lambda: fake_web(panel) if panel.view is None else None)
    try:
        panel.backend_status(False)
        app.processEvents()
        panel.switch_mode('original')
        assert panel.view.loads[0].isLocalFile()
        assert panel._probe is None
        panel._loaded(True)
        panel.backend_status(False)
        assert panel.ready and len(panel.view.loads) == 1
        panel.dispose()
        panel.backend_status(True)
        assert len(panel.view.loads) == 1
    finally:
        panel.dispose()
