"""Gemini Live JSON帧；不落盘音频、不回显服务端敏感正文。"""
import base64
import re


def setup_frame(cfg, system):
    generation = {'responseModalities': ['AUDIO']}
    if cfg['voice'].strip():
        generation['speechConfig'] = {'voiceConfig': {'prebuiltVoiceConfig': {'voiceName': cfg['voice'].strip()}}}
    setup = {'model': 'models/' + cfg['model'].removeprefix('models/'),
             'generationConfig': generation, 'systemInstruction': {'parts': [{'text': system}]}}
    if cfg['transcription']:
        setup.update(inputAudioTranscription={}, outputAudioTranscription={})
    if cfg.get('context_compression', True):
        setup['contextWindowCompression'] = {'slidingWindow': {}}
    return {'setup': setup}


def audio_frame(pcm):
    return {'realtimeInput': {'audio': {'mimeType': 'audio/pcm;rate=16000',
                                       'data': base64.b64encode(pcm).decode('ascii')}}}


def events(packet):
    result = []
    if 'error' in packet:
        code = str(packet['error'].get('code', ''))
        hint = {'400': '模型、声音或初始化参数不受支持，请核对Live设置；中转不兼容时可关闭上下文压缩',
                '401': '客户端密钥无效', '403': '无权限使用此Live模型',
                '404': 'Live路径或模型不存在', '429': '配额不足或并发已满',
                '500': '上游服务异常', '503': '上游模型暂时不可用'}.get(code, '请检查Live模型、权限与中转日志')
        raise ValueError('实时语音服务返回错误：' + hint + ('（' + code + '）' if code.isdigit() else ''))
    if 'setupComplete' in packet:
        result.append(('ready', None))
    if 'goAway' in packet:
        result.append(('go_away', None))
    if packet.get('toolCall', {}).get('functionCalls'):
        raise ValueError('此实时通话未开放工具执行，请结束后使用桌面操作入口')
    content = packet.get('serverContent', {})
    if content.get('interrupted'):
        result.append(('interrupted', None))
    # interrupted包中的模型音频/字幕属于刚被打断的回复，不能清空后再次播放。
    for part in ([] if content.get('interrupted') else content.get('modelTurn', {}).get('parts', [])):
        inline = part.get('inlineData')
        if inline:
            match = re.fullmatch(r'audio/pcm;\s*rate=(\d+)', inline.get('mimeType', ''))
            if not match or int(match[1]) not in (16000, 22050, 24000, 32000, 44100, 48000):
                raise ValueError('实时语音返回不支持的PCM格式或采样率')
            pcm = base64.b64decode(inline['data'], validate=True)
            if len(pcm) % 2:
                raise ValueError('实时语音返回的16位PCM长度无效')
            result.append(('audio', (int(match[1]), pcm)))
    for field, role in (('inputTranscription', 'input'), ('outputTranscription', 'output')):
        if role == 'output' and content.get('interrupted'):
            continue
        text = content.get(field, {}).get('text')
        if text:
            result.append((role, str(text)))
        if role == 'input' and content.get(field, {}).get('finished'):
            result.append(('input_complete', None))
    if content.get('generationComplete') and not content.get('interrupted'):
        result.append(('generation_complete', None))
    if content.get('turnComplete'):
        result.append(('turn_complete', None))
    return result
