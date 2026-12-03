"""发布不使用工作配置、两版入口正确、自动覆盖被阻断。"""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_build_environment_excludes_unrelated_tool_dll_directories(monkeypatch):
    import os
    import sys

    from release_build import isolated_build_environment

    monkeypatch.setenv('PATH', 'C:/unrelated/poppler/bin;C:/unrelated/icu/bin')
    monkeypatch.setenv('PET_BUILD_MARKER', 'preserved')
    result = isolated_build_environment()
    paths = [Path(value) for value in result['PATH'].split(os.pathsep)]
    assert paths == [Path(sys.executable).resolve().parent,
                     Path(os.environ['SystemRoot']) / 'System32',
                     Path(os.environ['SystemRoot'])]
    assert result['PET_BUILD_MARKER'] == 'preserved'
    assert os.environ['PATH'].startswith('C:/unrelated/')


def test_release_defaults_ignore_private_config_and_are_opt_in(tmp_path):
    from release_build import prepare_example, release_defaults
    (tmp_path / 'config.json').write_text('{"api_key":"PRIVATE","pet_name":"私密"}', encoding='utf-8')
    result = json.loads(prepare_example(tmp_path).read_text(encoding='utf-8'))
    assert result == release_defaults()
    assert 'PRIVATE' not in json.dumps(result, ensure_ascii=False)
    assert result['auto_mode'] is False and result['enable_tts'] is False
    assert result['auto_check_update'] is False
    assert result['api_key'] == result['tts_api_key'] == result['tencent_secret_key'] == ''


def test_payload_rejects_runtime_data_and_nondefault_config(tmp_path):
    from release_build import release_defaults, validate_payload
    (tmp_path / 'config.json').write_text(json.dumps(release_defaults()), encoding='utf-8')
    validate_payload(tmp_path)
    private = tmp_path / '_internal' / 'memory.json'
    private.parent.mkdir()
    private.write_text('[]', encoding='utf-8')
    with pytest.raises(ValueError, match='运行数据'):
        validate_payload(tmp_path)
    private.unlink()
    (tmp_path / 'config.json').write_text('{"api_key":"PRIVATE"}', encoding='utf-8')
    with pytest.raises(ValueError, match='默认配置'):
        validate_payload(tmp_path)


@pytest.mark.parametrize('name', ['HaGemi.spec', 'HaGemiDynamic.spec'])
def test_specs_use_extended_entry_and_explicit_dynamic_imports(name):
    source = (ROOT / name).read_text(encoding='utf-8')
    assert "'original_main.py'" in source
    assert "'main'" in source and "'main_dynamic'" in source
    assert 'prepare_example(BASE_DIR)' in source


@pytest.mark.parametrize('name', ['HaGemi.spec', 'HaGemiDynamic.spec'])
def test_spec_collects_windows_automation_native_library(name, tmp_path, monkeypatch):
    """执行实际spec的收集逻辑；不编译，不访问桌面。"""
    import runpy
    from types import SimpleNamespace

    import PyInstaller.utils.hooks as hooks
    import release_build

    captured = {}
    def analysis(_scripts, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(pure=[], scripts=[], binaries=kwargs['binaries'], datas=kwargs['datas'])

    monkeypatch.setattr(hooks, 'collect_all', lambda _name: ([], [], []))
    monkeypatch.setattr(release_build, 'prepare_example', lambda _base: tmp_path / 'config.example.json')
    runpy.run_path(str(ROOT / name), init_globals={
        'SPECPATH': str(ROOT), 'Analysis': analysis, 'PYZ': lambda *_a: None,
        'EXE': lambda *_a, **_kw: None, 'COLLECT': lambda *_a, **_kw: None,
    })
    binaries = captured['binaries']
    matches = [(Path(source), destination) for source, destination in binaries
               if Path(source).name == 'UIAutomationClient_VC140_X64.dll']
    assert matches, '桌面操作依赖的uiautomation原生DLL必须进入发布目录'
    assert matches[0][0].is_file()
    assert matches[0][1].replace('\\', '/') == 'uiautomation/bin'


def test_frozen_mode_respects_edition_and_cli_override():
    from original_main import default_mode
    assert default_mode(frozen=True, executable='C:/桌宠/Ha-Gemi.exe') == 'classic'
    assert default_mode(frozen=True, executable='C:/桌宠/Ha-Gemi-Dynamic.exe') == 'dynamic'
    assert default_mode(frozen=False, executable='python.exe') == 'dynamic'


def test_frozen_autostart_uses_exe_and_preserves_custom_state_dir(monkeypatch, tmp_path):
    import subprocess

    import original_runtime
    executable = tmp_path / '安装 目录' / 'Ha-Gemi.exe'
    monkeypatch.setattr(original_runtime.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(original_runtime.sys, 'executable', str(executable))
    assert original_runtime.autostart_command('classic', executable.parent) == subprocess.list2cmdline([
        str(executable), '--mode', 'classic'])
    custom = tmp_path / '独立 状态'
    assert original_runtime.autostart_command('dynamic', custom) == subprocess.list2cmdline([
        str(executable), '--mode', 'dynamic', '--state-dir', str(custom.resolve())])


def test_fork_update_source_and_installer_cannot_overwrite(monkeypatch, tmp_path):
    import update_checker
    assert update_checker.GITHUB_REPO_OWNER == 'XboxNahida'
    assert update_checker.GITHUB_REPO_NAME == 'AstrBot-xiaoqi-'
    start = Mock()
    monkeypatch.setattr(update_checker.subprocess, 'Popen', start)
    assert update_checker.launch_auto_installer(str(tmp_path / 'src'), str(tmp_path), 'Ha-Gemi.exe') is False
    start.assert_not_called()


def test_download_rejects_other_repos_and_traversal_without_network(monkeypatch, tmp_path):
    from PyQt6.QtWidgets import QApplication

    import update_checker
    app = QApplication.instance() or QApplication([])
    network = Mock()
    monkeypatch.setattr(update_checker.requests, 'get', network)
    class ImmediateThread:
        def __init__(self, target, **kwargs):
            self.target = target
        def start(self):
            self.target()
    monkeypatch.setattr(update_checker.threading, 'Thread', ImmediateThread)
    checker = update_checker.UpdateChecker()
    errors = []
    checker.download_error.connect(errors.append)
    checker.download_asset_async('https://github.com/LYW199911/DesktopGeminiGirl/releases/download/v1/pet.zip', str(tmp_path), 'pet.zip')
    checker.download_asset_async('https://github.com/XboxNahida/AstrBot-xiaoqi-/releases/download/v1/pet.zip', str(tmp_path), '../pet.zip')
    app.processEvents()
    assert len(errors) == 2 and not checker.is_downloading
    network.assert_not_called()


def test_update_button_only_opens_manual_instructions(monkeypatch):
    from PyQt6.QtWidgets import QApplication

    from ui.update_dialog import UpdateDialog
    monkeypatch.setattr('update_checker.UpdateChecker.check_async', lambda self: None)
    app = QApplication.instance() or QApplication([])
    window = UpdateDialog()
    monkeypatch.setattr(window, '_open_github_release', lambda: None)
    download = Mock()
    monkeypatch.setattr(window.checker, 'download_asset_async', download)
    window.target_asset = {'name': 'pet.zip', 'browser_download_url': 'https://example.invalid/pet.zip'}
    try:
        window._start_auto_update()
        download.assert_not_called()
        assert '手动' in window.lbl_status.text()
        assert not window._is_auto_updating
    finally:
        window.close()
        app.processEvents()


def test_other_product_or_wrong_platform_release_never_offered(monkeypatch):
    import update_checker
    from update_checker import release_asset
    monkeypatch.setattr(update_checker.sys, 'platform', 'win32')
    def asset(name):
        return {'name': name, 'browser_download_url':
                'https://github.com/XboxNahida/AstrBot-xiaoqi-/releases/download/v1/' + name}
    assert release_asset({'assets': [asset('AstrBot-windows.zip')]}, dynamic=True) is None
    assert release_asset({'assets': [asset('Ha-Gemi-Dynamic-macos.zip')]}, dynamic=True) is None
    valid = asset('Ha-Gemi-Dynamic-windows.zip')
    assert release_asset({'assets': [valid]}, dynamic=True) == valid
    assert release_asset({'assets': [valid]}, dynamic=False) is None


def test_checksum_or_source_attachment_is_not_an_install_package(monkeypatch):
    import update_checker
    monkeypatch.setattr(update_checker.sys, 'platform', 'win32')
    def asset(name):
        return {'name': name, 'browser_download_url':
                'https://github.com/XboxNahida/AstrBot-xiaoqi-/releases/download/v1/' + name}
    checksum = asset('Ha-Gemi-Dynamic-windows.zip.sha256')
    package = asset('Ha-Gemi-Dynamic-windows.zip')
    symbols = asset('Ha-Gemi-Dynamic-windows-symbols.zip')
    source = asset('Ha-Gemi-Dynamic-windows-source.zip')
    assert update_checker.release_asset({'assets': [checksum, symbols, source]}, dynamic=True) is None
    assert update_checker.release_asset({'assets': [checksum, symbols, source, package]}, dynamic=True) == package


def test_release_without_pet_asset_does_not_trigger_new_version_notice(monkeypatch):
    from PyQt6.QtWidgets import QApplication

    import update_checker
    app = QApplication.instance() or QApplication([])
    class ImmediateThread:
        def __init__(self, target, **kwargs):
            self.target = target
        def start(self):
            self.target()
    monkeypatch.setattr(update_checker.threading, 'Thread', ImmediateThread)
    response = Mock(status_code=200)
    response.json.return_value = {'tag_name': 'v99.0', 'assets': [{'name': 'AstrBot.zip'}]}
    monkeypatch.setattr(update_checker.requests, 'get', lambda *args, **kwargs: response)
    checker = update_checker.UpdateChecker('v1.0-dynamic')
    replies = []
    checker.check_finished.connect(lambda *args: replies.append(args))
    checker.check_async()
    app.processEvents()
    assert replies and replies[0][1] is False
    assert '桌宠' in replies[0][2]
