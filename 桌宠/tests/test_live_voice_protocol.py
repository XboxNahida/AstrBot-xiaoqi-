"""Live配置与原生协议，不访问网络或音频设备。"""
import base64
import json
from types import SimpleNamespace

import pytest


def test_endpoint_normalization_and_rejection():
    from live_voice.config import websocket_url
    suffix = '/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent'
    for value in ('https://host/gemini/v1', 'https://host/gemini/v1beta', 'wss://host/gemini'):
        assert websocket_url(value) == 'wss://host/gemini' + suffix
    assert websocket_url('wss://host/gemini' + suffix) == 'wss://host/gemini' + suffix
    assert websocket_url('https://generativelanguage.googleapis.com/v1beta/openai') == (
        'wss://generativelanguage.googleapis.com' + suffix)
    for value in ('http://remote/gemini', 'wss://host?key=secret', 'wss://user:secret@host',
                  'https://host/v1/chat/completions', 'file:///secret'):
        with pytest.raises(ValueError):
            websocket_url(value)


@pytest.mark.parametrize('route', ['direct', 'original'])
def test_live_connection_keeps_existing_main_model_client_key_inheritance(route):
    from live_voice.config import LiveStore, connection
    controller = SimpleNamespace(bridge=SimpleNamespace(config={
        'route': route, 'active_profile': 'test', 'profiles': [{
            'id': 'test', 'base_url': 'https://relay.example/gemini/v1', 'key': 'client-only'}]}),
        config_mgr=SimpleNamespace(get=lambda key, default=None: {
            'api_provider': 'openai_compatible', 'custom_api_url': 'https://relay.example/gemini/v1',
            'api_key': 'client-only'}.get(key, default)))
    endpoint, headers = connection(LiveStore.defaults(), controller)
    assert endpoint.startswith('wss://relay.example/gemini/ws/')
    assert headers == {'x-goog-api-key': 'client-only'} and 'client-only' not in endpoint


def test_store_encrypts_key_and_preserves_broken_file(tmp_path):
    from live_voice.config import LiveStore
    store = LiveStore(tmp_path / 'live.json')
    cfg = store.load()
    cfg.update(inherit=False, url='https://host/gemini', key='secret-value')
    store.save(cfg)
    assert 'secret-value' not in store.path.read_text(encoding='utf-8')
    assert store.load() == cfg
    store.path.write_text('{broken', encoding='utf-8')
    with pytest.raises(ValueError):
        store.load()
    assert store.path.read_text(encoding='utf-8') == '{broken'


def test_setup_and_audio_frames():
    from live_voice.config import LiveStore
    from live_voice.protocol import audio_frame, setup_frame
    cfg = LiveStore.defaults()
    setup = setup_frame(cfg, '完整人格')['setup']
    assert setup['model'] == 'models/gemini-3.8-live'
    assert setup['systemInstruction']['parts'][0]['text'] == '完整人格'
    assert setup['generationConfig']['responseModalities'] == ['AUDIO']
    assert 'tools' not in setup and setup['inputAudioTranscription'] == {}
    pcm = b'\x00\x01' * 640
    frame = audio_frame(pcm)['realtimeInput']['audio']
    assert frame['mimeType'] == 'audio/pcm;rate=16000'
    assert base64.b64decode(frame['data']) == pcm
    assert setup['contextWindowCompression'] == {'slidingWindow': {}}
    cfg['context_compression'] = False
    assert 'contextWindowCompression' not in setup_frame(cfg, '')['setup']


def test_parse_interrupt_precedes_audio_and_uses_mime_rate():
    from live_voice.protocol import events
    packet = {'serverContent': {'interrupted': True,
        'modelTurn': {'parts': [{'inlineData': {'mimeType': 'audio/pcm;rate=24000',
            'data': base64.b64encode(b'\x00\x01').decode()}}]},
        'inputTranscription': {'text': '你好'}, 'outputTranscription': {'text': '听到了'},
        'turnComplete': True}}
    result = events(packet)
    assert result[0] == ('interrupted', None)
    assert not any(kind in ('audio', 'output') for kind, _ in result)
    assert ('input', '你好') in result
    assert result[-1][0] == 'turn_complete'
    assert events({'setupComplete': {}}) == [('ready', None)]


def test_model_audio_and_generation_end_and_transcription_end():
    from live_voice.protocol import events
    packet = {'serverContent': {'modelTurn': {'parts': [{'inlineData': {
        'mimeType': 'audio/pcm;rate=24000', 'data': 'AAE='}}]},
        'inputTranscription': {'text': '你好', 'finished': True},
        'outputTranscription': {'text': '收到'}, 'generationComplete': True}}
    result = events(packet)
    assert ('audio', (24000, b'\x00\x01')) in result
    assert ('input_complete', None) in result and ('generation_complete', None) in result
    assert ('output', '收到') in result


def test_old_live_settings_gain_optional_compression_and_validate_switch(tmp_path):
    from live_voice.config import LiveStore
    store = LiveStore(tmp_path / 'live.json')
    cfg = store.defaults()
    cfg.pop('context_compression', None)
    store.path.write_text(json.dumps(cfg), encoding='utf-8')
    loaded = store.load()
    assert loaded['context_compression'] is True
    loaded['context_compression'] = False
    store.save(loaded)
    assert store.load()['context_compression'] is False
    loaded['context_compression'] = 'yes'
    with pytest.raises(ValueError):
        store.save(loaded)


@pytest.mark.parametrize('mime,data', [('audio/mp3', 'AAAA'),
    ('audio/pcm;rate=24000', 'bad!'), ('audio/pcm;rate=0', 'AAAA'),
    ('audio/pcm;rate=24000', 'AA==')])
def test_reject_invalid_audio(mime, data):
    from live_voice.protocol import events
    with pytest.raises(ValueError):
        events({'serverContent': {'modelTurn': {'parts': [{'inlineData': {
            'mimeType': mime, 'data': data}}]}}})


def test_error_does_not_echo_server_body_or_credentials():
    from live_voice.protocol import events
    with pytest.raises(ValueError, match='配额') as caught:
        events({'error': {'code': 429, 'message': 'secret-value'}})
    assert 'secret-value' not in str(caught.value)
    json.dumps(events({'toolCall': {'functionCalls': []}}))
    with pytest.raises(ValueError, match='未开放工具'):
        events({'toolCall': {'functionCalls': [{'name': 'click'}]}})
