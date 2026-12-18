"""部署文件被Windows临时占用时有限重试，不访问正式安装目录。"""
import importlib.util
import time
from pathlib import Path

import pytest


def load_deploy():
    path = Path(__file__).resolve().parents[2] / '工具/部署实时语音安装版.py'
    spec = importlib.util.spec_from_file_location('copy_deploy_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_locked_program_retries_then_copies(tmp_path, monkeypatch):
    deploy = load_deploy()
    source, target = tmp_path / 'new.exe', tmp_path / 'old.exe'
    source.write_bytes(b'new-program')
    target.write_bytes(b'old-program')
    attempts, sleeps = [], []
    original = deploy.shutil.copy2
    def copy(src, dst):
        attempts.append(1)
        if len(attempts) < 3:
            exc = PermissionError('模拟共享占用')
            exc.winerror = 32
            raise exc
        return original(src, dst)
    monkeypatch.setattr(deploy.shutil, 'copy2', copy)
    monkeypatch.setattr(time, 'sleep', sleeps.append)
    deploy.copy_program(source, target)
    assert target.read_bytes() == b'new-program' and len(attempts) == 3 and len(sleeps) == 2


@pytest.mark.parametrize('code, expected', [(32, 25), (5, 1)])
def test_copy_retry_is_bounded_and_other_errors_propagate(tmp_path, monkeypatch, code, expected):
    deploy = load_deploy()
    attempts = []
    def fail(*args):
        attempts.append(1)
        exc = PermissionError('模拟占用或拒绝访问')
        exc.winerror = code
        raise exc
    monkeypatch.setattr(deploy.shutil, 'copy2', fail)
    monkeypatch.setattr(time, 'sleep', lambda _: None)
    with pytest.raises(PermissionError):
        deploy.copy_program(tmp_path / 'new', tmp_path / 'old')
    assert len(attempts) == expected
