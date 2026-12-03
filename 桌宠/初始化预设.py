"""仅补齐缺少的无密钥预设，绝不覆盖已有配置。"""
from pathlib import Path
import shutil

def main():
    root = Path(__file__).resolve().parent
    for source in sorted((root/'发布预设').glob('*.json')):
        target = root/source.name
        if not target.exists():
            with target.open('xb') as output, source.open('rb') as input_file:
                shutil.copyfileobj(input_file, output)

if __name__ == '__main__':
    main()
