"""Live配置与原生协议，不访问网络或音频设备。"""
import base64
import json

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


def test_parse_interrupt_precedes_audio_and_uses_mime_rate():
    from live_voice.protocol import events
    packet = {'serverContent': {'interrupted': True,
        'modelTurn': {'parts': [{'inlineData': {'mimeType': 'audio/pcm;rate=24000',
            'data': base64.b64encode(b'\x00\x01').decode()}}]},
        'inputTranscription': {'text': '你好'}, 'outputTranscription': {'text': '听到了'},
        'turnComplete': True}}
    result = events(packet)
    assert result[0] == ('interrupted', None)
    assert ('audio', (24000, b'\x00\x01')) in result
    assert ('input', '你好') in result and ('output', '听到了') in result
    assert result[-1][0] == 'turn_complete'
    assert events({'setupComplete': {}}) == [('ready', None)]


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
