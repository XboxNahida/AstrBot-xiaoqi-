"""旧配置保存失败不能破坏文件或提前发布新状态。"""
import json
from unittest.mock import patch

import pytest

import config_manager


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / 'config.json'
    path.write_text('{"pet_name": "原来的桌宠"}', encoding='utf-8')
    monkeypatch.setattr(config_manager, 'CONFIG_FILE', str(path))
    monkeypatch.setattr(config_manager, 'CYBER_WHALE_CONFIG', str(tmp_path / 'absent'))
    monkeypatch.setattr(config_manager.ConfigManager, '_instance', None)
    return config_manager.ConfigManager(), path


def test_config_replace_failure_preserves_file_and_memory(config):
    manager, path = config
    original = path.read_bytes()
    with patch('os.replace', side_effect=PermissionError('测试替换失败')):
        assert manager.save({'pet_name': '新名字'}) is False
    assert path.read_bytes() == original
    assert manager.get('pet_name') == '原来的桌宠'
    assert '保存失败' in manager.last_save_error
    assert not list(path.parent.glob('*.tmp'))


@pytest.fixture
def memory(config, monkeypatch):
    import brain.context_memory as module
    _, path = config
    monkeypatch.setattr(module, 'MEMORY_FILE', str(path.with_name('memory.json')))
    monkeypatch.setattr(module.ContextMemoryManager, '_instance', None)
    manager = module.ContextMemoryManager()
    manager.history = [{'text': '保留的记忆'}]
    manager.save()
    return manager


def test_memory_failure_preserves_disk_and_clear_does_not_lie(memory):
    from pathlib import Path
    path = Path(memory.memory_file)
    original = path.read_bytes()
    with patch('os.replace', side_effect=PermissionError('测试替换失败')):
        assert memory.clear() is False
    assert memory.history == [{'text': '保留的记忆'}]
    assert path.read_bytes() == original
    assert '保存失败' in memory.last_save_error
    assert not list(path.parent.glob('*.tmp'))


def test_memory_clear_works_even_when_persistence_disabled(memory):
    from pathlib import Path
    memory.config_mgr.set('enable_persistent_memory', False)
    assert memory.clear() is True
    assert memory.history == []
    assert json.loads(Path(memory.memory_file).read_text(encoding='utf-8')) == []


def test_memory_save_failure_can_retry_without_losing_history(memory):
    from pathlib import Path
    memory.history.append({'text': '还未保存的记忆'})
    with patch('os.fsync', side_effect=OSError('测试磁盘失败')):
        assert memory.save() is False
    assert len(json.loads(Path(memory.memory_file).read_text(encoding='utf-8'))) == 1
    assert len(memory.history) == 2
    assert memory.save() is True
    assert len(json.loads(Path(memory.memory_file).read_text(encoding='utf-8'))) == 2


def test_config_serialization_failure_never_truncates_file(config):
    manager, path = config
    original = path.read_bytes()
    assert manager.save({'invalid': object()}) is False
    assert path.read_bytes() == original
    assert 'invalid' not in manager.config
    assert not list(path.parent.glob('*.tmp'))


def test_config_success_commits_and_clears_previous_error(config):
    manager, path = config
    with patch('os.fsync', side_effect=OSError('测试磁盘失败')):
        assert manager.save({'pet_name': '失败'}) is False
    assert manager.save({'pet_name': '中文喵'}) is True
    assert manager.get('pet_name') == json.loads(path.read_text(encoding='utf-8'))['pet_name'] == '中文喵'
    assert manager.last_save_error == ''
    assert not list(path.parent.glob('*.tmp'))
