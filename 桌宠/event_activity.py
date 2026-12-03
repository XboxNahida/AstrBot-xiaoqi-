"""本地活动批次与安静候选；不截图、不读输入内容、不调用模型。"""
import random

from smart_policy import scene_key


class EventActivity:
    def __init__(self, *, uniform=None):
        self.uniform = uniform or random.uniform
        self.task = None
        self.samples = 0
        self.had_activity = False
        self.quiet_at = None
        self.interval = None
        self.was_active = False

    def mark_request(self, now, cfg):
        self.samples = 0
        self.had_activity = False
        self.interval = (cfg['quiet_min_minutes'], cfg['quiet_max_minutes'])
        self.quiet_at = now + self.uniform(*self.interval) * 60

    def observe(self, info, now, cfg):
        interval = (cfg['quiet_min_minutes'], cfg['quiet_max_minutes'])
        if self.quiet_at is None or interval != self.interval:
            self.mark_request(now, cfg)
        task = (scene_key(info), info.get('hwnd'))
        if task != self.task:
            self.task, self.samples = task, 0
        valid = (info.get('desktop_available', True) and info.get('window_valid', True)
                 and info.get('title') and info.get('process') and not info.get('is_self'))
        if not valid or info.get('is_idle'):
            self.mark_request(now, cfg)
            return None
        changed = bool(info.get('input_changed') or info.get('gamepad_active'))
        active = bool(info.get('user_active'))
        rhythm = self.was_active and not active
        self.was_active = active
        if changed:
            self.samples += 1
            self.had_activity = True
        if cfg['activity_enabled'] and self.samples >= cfg['activity_samples']:
            count, self.samples = self.samples, 0
            return {'source': 'activity', 'base_probability': cfg['activity_probability'],
                    'event_reason': f'同一窗口累计{count}个活动采样（非具体按键数）'}
        if (cfg['activity_enabled'] and cfg['rhythm_enabled'] and rhythm
                and self.samples >= max(2, cfg['activity_samples'] // 3)):
            self.samples = 0
            return {'source': 'rhythm', 'base_probability': cfg['activity_probability'],
                    'event_reason': '同一窗口持续操作后转为阅读/停顿（仅本地活动节奏，不推断任务结果）'}
        if now >= self.quiet_at:
            continuing = (self.had_activity or info.get('user_active') or info.get('media_playing')
                          or info.get('scene') in {'text', 'browser', 'ai', 'video', 'game'})
            self.mark_request(now, cfg)
            if cfg['quiet_enabled'] and continuing:
                return {'source': 'quiet', 'base_probability': cfg['quiet_probability'],
                        'event_reason': '长期安静，当前仍有活动或阅读/媒体场景证据'}
        return None
