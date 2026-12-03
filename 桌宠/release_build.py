"""在全新目录构建；仅携带程序资源和无凭据默认配置。"""
import argparse
import copy
import importlib.util
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

from atomic_json import write_json
from config_manager import DEFAULT_CONFIG


def isolated_build_environment():
    environment = os.environ.copy()
    if sys.platform == 'win32':
        # 不继承外部工具的同名DLL，例如Poppler的ICU会遮蔽Windows ICU。
        windows = Path(os.environ['SystemRoot'])
        environment['PATH'] = os.pathsep.join(map(str, (
            Path(sys.executable).resolve().parent, windows / 'System32', windows)))
    return environment


def release_defaults():
    config = copy.deepcopy(DEFAULT_CONFIG)
    config.update(auto_mode=False, enable_tts=False, auto_check_update=False)
    return config


def prepare_example(base):
    path = Path(base) / 'build' / '发布默认值' / 'config.example.json'
    write_json(path, release_defaults())
    return path


def validate_payload(root):
    root = Path(root)
    for path in root.rglob('*'):
        if path.is_symlink():
            raise ValueError('发布目录不得包含符号链接')
        if not path.is_file():
            continue
        if path.name in ('config.json', 'config.example.json'):
            if json.loads(path.read_text(encoding='utf-8')) != release_defaults():
                raise ValueError('发布物包含非默认配置')
        elif (path.suffix.lower() in ('.sqlite', '.sqlite3', '.db', '.log', '.jsonl', '.tmp')
              or path.name.endswith('_settings.json')
              or path.name in ('memory.json', 'smart_state.json', 'companion_runtime.json')
              or any(part in ('voice_cache', '答疑历史', 'recordings') for part in path.relative_to(root).parts)):
            raise ValueError('发布物包含运行数据：' + path.relative_to(root).as_posix())


def build(mode='dynamic'):
    if importlib.util.find_spec('PyInstaller') is None:
        raise RuntimeError('当前环境未安装PyInstaller，尚未生成EXE。请在专用构建环境安装后再打包。')
    base = Path(__file__).resolve().parent
    name = 'Ha-Gemi-Dynamic' if mode == 'dynamic' else 'Ha-Gemi'
    spec = 'HaGemiDynamic.spec' if mode == 'dynamic' else 'HaGemi.spec'
    # UUID目录永不复用旧dist，防止旧的配置/数据库混入新包。
    identifier = uuid.uuid4().hex
    staging = base / 'build' / ('发布暂存-' + identifier)
    staging.mkdir(parents=True)
    validate_payload(base / 'assets')
    subprocess.run([sys.executable, '-m', 'PyInstaller', spec, '--noconfirm', '--clean',
                    '--distpath', str(staging / 'dist'), '--workpath', str(staging / 'work')],
                   cwd=base, env=isolated_build_environment(), check=True)
    payload = staging / 'dist' / name
    if not (payload / (name + '.exe')).is_file():
        raise RuntimeError('未找到预期桌宠EXE，构建结果未发布。')
    write_json(payload / 'config.json', release_defaults())
    validate_payload(payload)
    output = base / 'dist' / (name + '-' + identifier[:12])
    output.parent.mkdir(exist_ok=True)
    payload.rename(output)
    return output


def main():
    parser = argparse.ArgumentParser(description='桌宠隔离构建（不复制工作配置/历史）')
    parser.add_argument('--mode', choices=('classic', 'dynamic'), default='dynamic')
    args = parser.parse_args()
    try:
        print('构建完成：' + str(build(args.mode)))
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print('构建未发布：' + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
