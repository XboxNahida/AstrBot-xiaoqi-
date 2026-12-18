"""Live独立配置；凭据沿用客户端配置或DPAPI保护。"""
import copy
import json
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from atomic_json import write_json
from companion_config import _secret, validate_endpoint

LIVE_PATH = '/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent'


def websocket_url(value):
    parts = urlsplit(str(value).strip().rstrip('/'))
    scheme = {'https': 'wss', 'http': 'ws'}.get(parts.scheme, parts.scheme)
    path = parts.path.rstrip('/')
    if not path.endswith('.GenerativeService.BidiGenerateContent'):
        if '/ws/' in path or path.endswith('/chat/completions'):
            raise ValueError('请填写Gemini原生地址前缀或Live完整WSS地址')
        for suffix in ('/v1beta/openai', '/v1alpha/openai', '/v1beta', '/v1alpha', '/v1'):
            if path.endswith(suffix):
                path = path[:-len(suffix)]
                break
        path += LIVE_PATH
    return validate_endpoint(urlunsplit((scheme, parts.netloc, path, parts.query, parts.fragment)), websocket=True)


class LiveStore:
    def __init__(self, path):
        self.path = Path(path)

    @staticmethod
    def defaults():
        return {'version': 1, 'inherit': True, 'url': '', 'key': '', 'model': 'gemini-3.8-live',
                'persona': 'current', 'voice': '', 'input_device': '', 'output_device': '',
                'volume': 80, 'setup_timeout': 30, 'transcription': True, 'context_compression': True}

    @staticmethod
    def validate(cfg):
        for field in ('inherit', 'transcription', 'context_compression'):
            if type(cfg.get(field, True)) is not bool:
                raise ValueError('实时语音开关无效')
        for field in ('url', 'key', 'model', 'persona', 'voice', 'input_device', 'output_device'):
            if not isinstance(cfg[field], str):
                raise ValueError('实时语音配置格式无效')  # noqa: TRY004 -- 统一配置验证错误接口。
        if not cfg['model'].strip() or len(cfg['model']) > 200 or any(c.isspace() for c in cfg['model']):
            raise ValueError('请填写有效的Live模型名称')
        if not cfg['inherit']:
            websocket_url(cfg['url'])
        for field, low, high in (('volume', 0, 100), ('setup_timeout', 5, 120)):
            if type(cfg[field]) is not int or not low <= cfg[field] <= high:
                raise ValueError('音量应为0至100，初始化超时应为5至120秒')
        if '\n' in cfg['key'] or '\r' in cfg['key']:
            raise ValueError('密钥不能包含换行')

    def load(self):
        if not self.path.exists():
            return self.defaults()
        try:
            cfg = {**self.defaults(), **json.loads(self.path.read_text(encoding='utf-8'))}
            cfg['key'] = _secret(cfg['key'], False)
            self.validate(cfg)
            return cfg
        except (ValueError, TypeError, KeyError) as exc:
            raise ValueError('实时语音配置读取失败，原文件已保留，请重新保存此页。') from exc

    def save(self, cfg):
        self.validate(cfg)
        stored = copy.deepcopy(cfg)
        stored['key'] = _secret(stored['key'], True)
        write_json(self.path, stored)


def connection(cfg, controller):
    """每次开始时取一次快照，不读取服务器配置或复用云端WS密钥。"""
    LiveStore.validate(cfg)
    url, key = cfg['url'], cfg['key']
    if cfg['inherit']:
        bridge = controller.bridge.config
        if bridge.get('route') == 'original':
            original = controller.config_mgr
            provider = original.get('api_provider', 'gemini').lower()
            if provider not in ('gemini', 'google', 'openai', 'openai_compatible'):
                raise ValueError('此原通道不支持继承，请填写实时语音专用中转地址和密钥')
            url = ('https://generativelanguage.googleapis.com/v1beta' if provider in ('gemini', 'google')
                   else original.get('custom_api_url', ''))
            key = original.get('api_key', '')
        else:
            profile = next((p for p in bridge.get('profiles', [])
                            if p.get('id') == bridge.get('active_profile')), {})
            url, key = profile.get('base_url', ''), profile.get('key', '')
    if not key.strip() or '\n' in key or '\r' in key:
        raise ValueError('缺少有效的客户端访问密钥，请在云端与模型或实时语音页填写')
    endpoint = websocket_url(url)
    # 官方直连以x-goog-api-key鉴权，中转同时支持该请求头。
    return endpoint, {'x-goog-api-key': key.strip()}
