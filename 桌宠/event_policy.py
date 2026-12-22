"""单模型事件锐评的持久成功额度、挂机锁与互动日统计。"""
import copy
import datetime as dt
import math
import uuid

from smart_policy import SmartPolicy, _locked

CRITIQUE_KINDS = frozenset(('manual', 'passive', 'icebreaker', 'idle', 'interaction', 'care'))
STAT_KEYS = ('click', 'drag', 'fling', 'sling', 'candidate', 'hit', 'success', 'failure')


def day_key(now):
    return dt.datetime.fromtimestamp(now).strftime('%Y-%m-%d')


class EventPolicy(SmartPolicy):
    def __init__(self, cfg, path):
        super().__init__(cfg, path)
        migrate = 'critique_days' not in self.state
        self.state.setdefault('critique_days', {})
        if migrate and self.state['calls']:
            # 旧账没有成功标记，保守沿用已记锐评；已知聊天/总结不迁入。
            day = self.state.get('day', '')
            calls = sum(day_key(at) == day for at in self.state['calls'])
            kinds = self.state.get('requests_by_kind', {})
            imported = min(calls, sum(kinds.get(kind, 0) for kind in CRITIQUE_KINDS)) if kinds else calls
            if imported:
                ledger = self._ledger_day(day)
                ledger.update(success=imported, attempts=imported, imported_attempts=imported)
                ledger['by_kind'] = {key: value for key, value in kinds.items() if key in CRITIQUE_KINDS}
        self.state.setdefault('event_seen', {})
        self.state.setdefault('event_idle', {'active': False, 'attempted': False, 'user_at': 0})
        self.state.setdefault('interaction_days', {})
        self.state.setdefault('reservations', {})
        self.state.setdefault('settled_requests', [])
        self._gestures = []
        # 进程重启不会重发未确认请求，也不能永久占住最后一个名额。
        for reservation in self.state['reservations'].values():
            if reservation['kind'] in CRITIQUE_KINDS:
                self._ledger_day(reservation['day'])['failed'] += 1
        self.state['reservations'] = {}
        self.save()

    def _ledger_day(self, day):
        return self.state['critique_days'].setdefault(day, {'success': 0, 'failed': 0,
                                                           'attempts': 0, 'by_kind': {}})

    @_locked
    def ledger(self, now):
        return self._ledger_day(day_key(now))

    def _budget_day(self, now):
        # 系统日期回拨不能再次获得已经用过的额度。
        day = max(day_key(now), self.state.get('latest_budget_day', ''))
        self.state['latest_budget_day'] = day
        return day

    @_locked
    def available(self, now):
        day = self._budget_day(now)
        pending = sum(r['day'] == day and r['kind'] in CRITIQUE_KINDS
                      for r in self.state['reservations'].values())
        return max(0, self.cfg['event_settings']['daily_limit'] - self._ledger_day(day)['success'] - pending)

    @_locked
    def budget(self, now, kind='passive'):
        self._day(now)
        if kind in CRITIQUE_KINDS and not self.available(now):
            day = self._budget_day(now)
            if self._ledger_day(day)['success'] >= self.cfg['event_settings']['daily_limit']:
                return False, '今日成功锐评额度已用完，可修改上限或明日继续'
            return False, '剩余额度已由在途请求占用，等待当前请求完成'
        if self.cfg['strategy'] == 'legacy':
            allowed, reason = super().budget(now)
            if not allowed:
                return allowed, reason
        elif self.cfg['token_limit_enabled']:
            if self.state['unknown_usage']:
                return False, '服务未返回usage，Token预算保护已暂停模型调用'
            reserve = self.cfg['max_output_tokens'] if self.cfg['short_output'] else 4096
            if self.state['tokens'] + reserve > self.cfg['daily_tokens']:
                return False, '达到今日Token预算（含输出预留）'
        return True, ''

    @_locked
    def request_gate(self, now, kind='passive'):
        """锐评接收中互斥；仅在完整完成/失败后计冷却，聊天与总结独立。"""
        if kind not in CRITIQUE_KINDS:
            return True, ''
        if any(r['kind'] in CRITIQUE_KINDS for r in self.state['reservations'].values()):
            return False, '锐评接收中，请等待完整回复'
        ended = self.state.get('critique_completed_at')
        if ended is not None and now < ended:
            # 系统时间回拨时重新计一次短冷却，不能静默等待墙钟追上旧时间。
            ended = self.state['critique_completed_at'] = now
            self.save()
        cooldown = self.cfg['event_settings']['completion_cooldown_seconds']
        remaining = cooldown - max(0, now - ended) if ended is not None else 0
        if remaining > 0:
            return False, f'锐评完成后冷却，剩余{math.ceil(remaining)}秒'
        return True, ''

    @_locked
    def reserve(self, info, now, *, kind='passive', check_budget=False):
        # 所有锐评入口始终检查共同成功上限；非锐评不消耗此额度。
        if check_budget or kind in CRITIQUE_KINDS:
            allowed, reason = self.budget(now, kind)
            if not allowed:
                raise ValueError(reason)
        allowed, reason = self.request_gate(now, kind)
        if not allowed:
            raise ValueError(reason)
        identity = uuid.uuid4().hex
        day = self._budget_day(now)
        self.state['reservations'][identity] = {'day': day, 'at': now, 'kind': kind,
                                                'interaction': info.get('interaction', '')}
        if kind in CRITIQUE_KINDS:
            self._ledger_day(day)['attempts'] += 1
        super().reserve(info, now, kind=kind, check_budget=False)
        return identity

    @_locked
    def complete(self, result, success, now, *, reservation=None):
        if reservation is not None and reservation in self.state['settled_requests']:
            return
        pending = self.state['reservations'].pop(reservation, None)
        if reservation is not None and pending is None:
            return
        if pending and pending['kind'] in CRITIQUE_KINDS:
            self.state['critique_completed_at'] = now
            ledger = self._ledger_day(pending['day'])
            ledger['success' if success else 'failed'] += 1
            if success:
                kind = pending['kind']
                ledger['by_kind'][kind] = ledger['by_kind'].get(kind, 0) + 1
            if pending.get('interaction'):
                self._stat(pending['day'], 'success' if success else 'failure', now=pending['at'])
        if reservation:
            self.state['settled_requests'] = (self.state['settled_requests'] + [reservation])[-1000:]
        if success:
            self.failed_at = 0
        super().complete(result, success, now)

    @_locked
    def probability(self, base, now):
        available = self.available(now)
        if not available:
            return 0.
        cfg = self.cfg['event_settings']
        limit = max(1, cfg['daily_limit'])
        ratio = available / limit
        if not cfg['dynamic_probability']:
            return float(base)
        clock = dt.datetime.fromtimestamp(now)
        hour = clock.hour + clock.minute / 60 + clock.second / 3600
        # 按 08:00–23:00 全天时间进度平滑配速：早上消耗超前时即开始降概率，避免白天耗尽、晚上无额度。
        day_progress = min(1., max(.05, (hour - 8.) / 15.))
        used_ratio = 1. - ratio
        pace = day_progress / used_ratio if used_ratio > day_progress else 1.
        reserve = 1.
        if ratio < .3:
            remaining = min(1., max(0., (23. - hour) / 15.))
            reserve = (ratio / .3) ** (1. + remaining)
        return base * min(pace, reserve)

    @property
    def idle_active(self):
        return self.state['event_idle']['active']

    @_locked
    def note_user_activity(self, now):
        self.state['event_idle'].update(active=False, attempted=False, user_at=now)
        self.save()

    @_locked
    def idle_candidate(self, info, now):
        state = self.state['event_idle']
        if info.get('user_active') or (info.get('idle_seconds') is not None and info['idle_seconds'] < 5):
            if state['active']:
                self.note_user_activity(now)
            return False
        if info.get('is_idle') and now - state['user_at'] >= 300:
            state['active'] = True
        if state['active'] and not state['attempted']:
            state['attempted'] = True
            self.save()
            return self.cfg['event_settings']['idle_once']
        return False

    @_locked
    def consume_event(self, identity, now):
        if not identity or identity in self.state['event_seen']:
            return False
        self.state['event_seen'][identity] = now
        self.save()
        return True

    def _stat(self, day, key, amount=1, *, now):
        row = self.state['interaction_days'].setdefault(day, {'date': day, 'revision': 0,
                    'counts': dict.fromkeys(STAT_KEYS, 0), 'observed_at': now})
        row['utc_offset_minutes'] = int(dt.datetime.fromtimestamp(now).astimezone().utcoffset().total_seconds() / 60)
        row['counts'][key] += amount
        row['revision'] += 1
        row['observed_at'] = max(row['observed_at'], now)

    @_locked
    def record_interaction(self, kind, now):
        if kind not in ('click', 'drag', 'fling', 'sling'):
            return
        self.note_user_activity(now)
        self._stat(day_key(now), kind, now=now)
        self._gestures.append((kind, now))
        self._gestures = self._gestures[-200:]
        self.save()

    @_locked
    def discard_interactions(self):
        self._gestures.clear()

    @_locked
    def take_interaction(self, now):
        # 未达阈值的零散手势保留至各自窗口过期，不能被本地轮询提前清空。
        self._gestures = [(kind, at) for kind, at in self._gestures
                          if 0 <= now - at <= self.cfg['event_settings']['interactions'][kind]['window_seconds']]
        if not self._gestures:
            return None
        for kind in ('sling', 'fling', 'drag', 'click'):
            cfg = self.cfg['event_settings']['interactions'][kind]
            count = sum(k == kind for k, _at in self._gestures)
            if cfg['enabled'] and count > cfg['threshold']:
                self._gestures = []
                self._stat(day_key(now), 'candidate', now=now)
                self.save()
                return {'interaction': kind, 'count': count, 'base_probability': cfg['probability']}
        return None

    @_locked
    def interaction_hit(self, now):
        self._stat(day_key(now), 'hit', now=now)
        self.save()

    @_locked
    def interaction_reports(self, now):
        cutoff = now - 172800
        return [copy.deepcopy(row) for _day, row in sorted(self.state['interaction_days'].items())
                if row['observed_at'] >= cutoff]

    @_locked
    def prune(self, now):
        cutoff_day = day_key(now - 172800)
        for key in ('interaction_days', 'critique_days'):
            pending_days = {r['day'] for r in self.state['reservations'].values()}
            self.state[key] = {day: row for day, row in self.state[key].items()
                               if day >= cutoff_day or day in pending_days}
        # 事件证据按容量保留，不以时间到期重新抽同一事件。
        self.state['event_seen'] = dict(sorted(self.state['event_seen'].items(), key=lambda i: i[1])[-2000:])
        self.save()
