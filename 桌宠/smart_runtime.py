"""本地事件门控与截图任务；只有通过门控才请求模型。"""

import copy
import random
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from event_activity import EventActivity
from event_config import CARE_EVENTS
from event_perception import EventPerception, sample_activity
from event_policy import EventPolicy
from perception.screen_capture import capture_screen_jpeg
from perception.window_tracker import get_foreground_window_info
from smart_config import SmartSettingsStore
from smart_models import SmartModelClient, SmartModelError
from smart_policy import dnd_active, scene_key
from smart_windows import ForegroundWatcher, microphone_active


class SmartCompanion(QObject):
    completed = pyqtSignal(object)
    usage_changed = pyqtSignal()
    engine_failed = pyqtSignal(int, int, str)

    def __init__(self, original, panel, state_dir):
        super().__init__(original)
        self.original, self.panel = original, panel
        self.cfg = copy.deepcopy(panel.config)
        self.policy = EventPolicy(self.cfg, Path(state_dir) / "smart_state.json")
        self.perception = EventPerception()
        self.activity = EventActivity()
        self._pending_candidate = None
        self._perception_lock = threading.RLock()
        self._manual_interaction_at = 0
        self._synced_interactions = {}
        self._last_sync = 0
        self._last_prune = 0
        self._last_probability = None
        self.generation, self.closed, self.worker = 0, False, None
        self.last_interaction = time.time()
        self._mic_active = microphone_active() if self.cfg["meeting_enabled"] else False
        self._owns_busy = False
        self.interaction_timer = QTimer(self)
        self.interaction_timer.setSingleShot(True)
        self.interaction_timer.setInterval(0)  # 仅投递到下一事件循环，不等待手势停顿。
        self.interaction_timer.timeout.connect(self.poll)
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.poll)
        self.watcher = ForegroundWatcher(self)
        self.watcher.changed.connect(self.poll)
        self.completed.connect(self._complete)
        self.usage_changed.connect(lambda: self._status("模型用量已更新"))
        self.engine_failed.connect(self._engine_failed)
        panel.settings_saved.connect(self.apply)
        original.speaker.set_blocker(self.blocked)
        self.apply(self.cfg)

    def blocked(self):
        return getattr(getattr(self.original, 'live_voice', None), 'busy', False) or dnd_active(self.cfg) or (self.cfg["meeting_enabled"] and (
            self._mic_active or getattr(self.original, "_voice_recording", False)))

    def apply(self, config):
        self.generation += 1
        SmartSettingsStore.validate(config)
        self.cfg = copy.deepcopy(config)
        self.policy.cfg = self.cfg
        self.policy.current, self.policy.consumed = None, False
        self.policy.discard_interactions()
        self._pending_candidate = None
        if self._owns_busy:
            self.original._is_analyzing = False
            self._owns_busy = False
        # 保存配置不结束在途请求的思考提示；旧结果仍在完成回调中结算。
        self._refresh_thinking()
        self.original.speaker.apply_config(self.cfg)
        self.watcher.stop()
        if self.closed:
            return
        if self.cfg["enabled"]:
            self.original.monitor_timer.stop()
            if self.cfg["events_enabled"]:
                self.watcher.start()
        else:
            self.original.monitor_timer.start(2500)
        # 低成本本地检测也负责麦克风/免打扰停播；此定时器不直接调用模型。
        self.timer.start()
        self._status("智能模式已启用" if self.cfg["enabled"] else "原固定巡逻模式；播报规则可独立生效")

    def _perceive(self, now):
        activity = sample_activity()
        features = getattr(self.original, 'features', None)
        media = getattr(features, 'snapshot', {}).get('media')
        if time.monotonic() - getattr(features, 'media_observed_at', -1e12) > 10:
            media = None
        with self._perception_lock:
            info = self.perception.observe(get_foreground_window_info(), now,
                idle_seconds=activity['idle_seconds'], media=media, gamepad_active=activity['gamepad_active'],
                input_tick=activity.get('input_tick'))
        info.update(desktop_available=activity['desktop_available'], idle_seconds=activity['idle_seconds'])
        return info

    def _describe_request(self, info, now):
        if 'foreground_programs' in info and 'window_observed_seconds' in info:
            return dict(info)
        raw = get_foreground_window_info()
        # 只给同一目标补句柄；前台已切换时不能借新窗口时长填旧标题。
        if (raw.get('process'), raw.get('title')) == (info.get('process'), info.get('title')):
            info = {**raw, **info}
        with self._perception_lock:
            return self.perception.observe(info, now)

    def handle_interaction(self, kind):
        if self.closed:
            return
        now = time.time()
        self.policy.record_interaction(kind, now)
        self.interaction_timer.start()

    def request_care(self, event, fallback):
        """养成节点仅抽一次概率；不积压、不截图、不打断本地演出。"""
        if (self.closed or event not in CARE_EVENTS or not self.cfg['enabled']
                or not self.original.auto_mode or self.blocked()
                or not self.original.pet.isVisible() or self.original._is_analyzing
                or (self.worker and self.worker.is_alive()) or self.original.voice_input.busy
                or self.original.bridge.busy or self.original.bridge.summary_busy):
            return False
        desktop = getattr(self.original, 'desktop_control', None)
        if desktop is not None and desktop.busy:
            return False
        now = time.time()
        if not self.policy.request_gate(now, 'care')[0] or not self.policy.budget(now, 'care')[0]:
            return False
        probability = self.policy.probability(self.cfg['event_settings']['care_probabilities'][event], now)
        if random.random() * 100 >= probability:
            return False
        return self.request({'care_event': event, 'event_reason': fallback,
                             '_care_deadline': now + 12, '_care_expected': self._bubble_text()}, 'care')

    def _bubble_text(self):
        bubble = getattr(self.original.pet, 'bubble', None)
        label = getattr(bubble, 'label', None)
        return getattr(bubble, '_full_text', label.text() if label is not None else '')

    def _sync_interactions(self, now):
        if now - self._last_prune >= 60:
            self.policy.prune(now)
            self._last_prune = now
        if not self.cfg['event_settings']['sync_interactions'] or now - self._last_sync < 15:
            return
        bridge = self.original.bridge
        if not bridge.config.get('cloud', {}).get('token'):
            return
        if 'interaction_daily' not in bridge.link.capabilities:
            return  # 旧云端由已有锐评观察日志捎带累计，不另造新协议消息。
        scope = bridge.link.journal.scope
        for report in self.policy.interaction_reports(now):
            key = (scope, report['date'])
            if self._synced_interactions.get(key) != report['revision']:
                try:
                    bridge.link.report({'_record_type': 'interaction_daily', **report})
                except (ValueError, OSError, RuntimeError):
                    self.original.logger.error('互动统计暂未写入待同步队列，本地累计保留，稍后补送')
                else:
                    self._synced_interactions[key] = report['revision']
        self._last_sync = now

    def _poll_events(self, now):
        info = self._perceive(now)
        idle = self.policy.idle_candidate(info, now)
        interaction = self.policy.take_interaction(now)
        identity = info.get('event_id')
        event = self.policy.consume_event(identity, now) if identity else False
        cfg = self.cfg['event_settings']
        local = self.activity.observe(info, now, cfg)
        # 忙碌/冷却继续采集，只保留最新一条；禁用或免打扰不积压。
        desktop = getattr(self.original, 'desktop_control', None)
        if self.blocked():
            self._pending_candidate = None
            self.activity.mark_request(now, cfg)
            self.original.speaker.stop()
            self._status('免打扰或麦克风使用中')
            return
        if not self.original.auto_mode or not info.get('desktop_available', True):
            self._pending_candidate = None
            self.activity.mark_request(now, cfg)
            self._status('自动感知暂停或桌面不可用')
            return
        kind, base = None, 0
        if idle:
            kind = 'idle'
        elif self.policy.idle_active:
            self._pending_candidate = (self._pending_candidate if self._pending_candidate
                                       and self._pending_candidate[0] == 'idle' else None)
            self._status('持续挂机：已处理进入事件，等待用户恢复操作')
        elif interaction:
            kind, base = 'interaction', interaction['base_probability']
            info.update(interaction=interaction['interaction'], interaction_count=interaction['count'])
        elif event and self.cfg['events_enabled'] and cfg['scenes'].get(info.get('scene'), True):
            kind = 'passive'
            base = cfg['probabilities'].get(info.get('event_level'), 20)
        elif local and self.cfg['events_enabled'] and cfg['scenes'].get(info.get('scene'), True):
            kind, base = 'passive', local['base_probability']
            info.update(event_reason=local['event_reason'])
        if kind is not None:
            self._pending_candidate = (kind, base, dict(info))
        allowed, reason = self.policy.request_gate(now)
        if not allowed:
            self._status(reason + ('；已保留最新候选' if self._pending_candidate else ''))
            return
        if ((desktop is not None and desktop.busy) or self.original._is_analyzing
                or (self.worker and self.worker.is_alive()) or self.original.voice_input.busy
                or self.original.bridge.summary_busy):
            self._status('当前任务进行中；继续本地采集并只保留最新候选')
            return
        candidate, self._pending_candidate = self._pending_candidate, None
        if candidate is None:
            self._status('持续挂机：等待恢复使用' if self.policy.idle_active else
                         '等待窗口变化、同窗活动或安静候选')
            return
        kind, base, snapshot = candidate
        if kind == 'idle':
            if not self.policy.idle_active or not cfg['idle_once']:
                return
        elif self.policy.idle_active:
            return
        elif kind == 'passive' and (not self.cfg['events_enabled']
                or info.get('is_self')
                or not info.get('window_valid', True)
                or not cfg['scenes'].get(info.get('scene'), True)
                or scene_key(snapshot) != scene_key(info)
                or snapshot.get('hwnd') != info.get('hwnd')):
            self._status('候选场景已改变，等待新的有效候选')
            return
        allowed, reason = self.policy.budget(now, kind)
        if not allowed:
            self._status(reason)
            return
        if kind != 'idle':
            self._last_probability = self.policy.probability(base, now)
            if random.random() * 100 >= self._last_probability:
                self._status(f'本批未命中概率（{self._last_probability:.1f}%），不截图、不请求')
                return
            if kind == 'interaction':
                self.policy.interaction_hit(now)
        self.activity.mark_request(now, cfg)
        # 使用最新时长/前台清单，保留候选原因及真实互动计数。
        info.update({key: snapshot[key] for key in ('event_reason', 'interaction', 'interaction_count') if key in snapshot})
        self.request(info, kind)

    def _thinking(self, value):
        if hasattr(self.original.pet, 'set_request_thinking'):
            self.original.pet.set_request_thinking(value)
        elif hasattr(self.original.pet, "set_thinking"):
            self.original.pet.set_thinking(value)

    def _refresh_thinking(self):
        with self.policy.lock:
            pending = any(item['kind'] in ('manual', 'passive', 'icebreaker', 'idle', 'interaction')
                          for item in self.policy.state['reservations'].values())
        self._thinking(not self.closed and pending)
        if (not self.closed and not pending and self.original._is_analyzing
                and hasattr(self.original.pet, 'set_thinking')):
            # 原聊天由原控制器回复回调结束，不能误拿锐评的专属所有权。
            self.original.pet.set_thinking(True)

    def _status(self, reason):
        with self.policy.lock:
            state = copy.deepcopy(self.policy.state)
        usage = str(state["tokens"]) + ("（有未知用量）" if state["unknown_usage"] else "")
        self.panel.status_label.setText(
            f"{reason}\n模型请求（近24小时）：{len(state['calls'])}；今日Token：{usage}；"
            f"已知输入/输出：{state['input_tokens']}/{state['output_tokens']}；"
            f"语音识别：{state['asr_calls']}次 / {state['asr_seconds']:.1f}秒；过滤：{state['asr_filtered']}次")
        ledger = self.policy.ledger(time.time())
        counts = state['interaction_days'].get(time.strftime('%Y-%m-%d'), {}).get('counts', {})
        automatic = sum(count for kind, count in ledger['by_kind'].items() if kind != 'manual')
        self.panel.status_label.setText(self.panel.status_label.text() +
            f"\n今日成功锐评：{ledger['success']}/{self.cfg['event_settings']['daily_limit']}；"
            f"其中自动{automatic}、手动{ledger['by_kind'].get('manual', 0)}；"
            f"失败{ledger['failed']}次（不扣额度）；可用{self.policy.available(time.time())}次。"
            f"\n全天互动：点击{counts.get('click', 0)}、拖放{counts.get('drag', 0)}、"
            f"甩飞{counts.get('fling', 0)}、弹射{counts.get('sling', 0)}。"
            + ("动态规划10:00—22:00，剩余不低于30%保持基础概率。"
               if self.cfg['event_settings']['dynamic_probability'] else "动态概率已关闭，使用基础概率。"))
        last = state.get("last_request", {})
        if last:
            thinking = f"；思考{last['reasoning_tokens']} Token" if "reasoning_tokens" in last else ""
            reason = last.get("finish_reason")
            ending = f"；结束：{'额度耗尽' if reason in ('length', 'MAX_TOKENS') else reason}" if reason else ""
            self.panel.status_label.setText(self.panel.status_label.text() +
                f"\n最近请求：{last.get('kind', '未知')}，输入{last.get('input_tokens', '未知')} / "
                f"输出{last.get('output_tokens', '未知')} Token{thinking}{ending}；人设{last.get('system_chars', '未知')}字符，"
                f"附加上下文{last.get('context_chars', '未知')}字符；截图{'有' if last.get('has_image') else '无'}。"
                "字符数不是Token，图片Token以服务商usage为准。")

    def poll(self):
        if self.closed:
            return
        now = time.time()
        self._sync_interactions(now)
        if getattr(getattr(self.original, 'live_voice', None), 'busy', False):
            self._pending_candidate = None
            self._status('实时通话中，暂停自动锐评和普通播报')
            return
        self._mic_active = microphone_active() if self.cfg['meeting_enabled'] else False
        if self.cfg['enabled'] and self.cfg['strategy'] == 'events':
            self._poll_events(now)
            return
        desktop = getattr(self.original, 'desktop_control', None)
        if desktop is not None and desktop.busy:
            return
        self._mic_active = microphone_active() if self.cfg["meeting_enabled"] else False
        if self.blocked():
            self.original.speaker.stop()
            self._status("免打扰或麦克风使用中")
            return
        if not self.cfg["enabled"]:
            self._status("原固定巡逻模式；播报规则可独立生效")
            return
        if not self.original.auto_mode:
            self._status("原自动感知总开关已暂停")
            return
        if self.original._is_analyzing or self.original.voice_input.busy or self.original.bridge.summary_busy:
            return
        info, now = get_foreground_window_info(), time.time()
        eligible, reason = self.policy.observe(info, now)
        if eligible and self.cfg["events_enabled"]:
            self.request(info, "passive")
        elif self.cfg["icebreaker_enabled"] and now - self.last_interaction >= self.cfg["icebreaker_minutes"] * 60:
            allowed, why = self.policy.eligible(info, now)
            stable = not self.cfg["debounce_enabled"] or now - self.policy.since >= self.cfg["debounce_seconds"]
            if allowed and stable and info.get("title") and not info.get("is_self"):
                self.request(info, "icebreaker")
            else:
                self._status(why or reason)
        else:
            self._status(reason if self.cfg["events_enabled"] else "场景事件调用已关闭")

    def generate(self, info, image, kind="passive"):
        if kind == "manual" and not self._request_cfg["enabled"]:
            method = self.original.engine.generate_critique
            method = getattr(method, "original_method", method)
            client = SmartModelClient(self.original, self._request_cfg, self._bridge_cfg)
            text = method(info.get('scene', 'general'), info.get('title', ''), info.get('process', ''), image,
                          observation_context=client._context(info))
            result = {'text': text, 'usage_known': False, '_original_recorded': True}
            if not getattr(self.original.engine._model_result, 'success', False):
                raise SmartModelError(text, result)
            return result
        return SmartModelClient(self.original, self._request_cfg, self._bridge_cfg).generate(info, image, kind)

    def generate_metered(self, info, image, kind, *, user_text="", bridge_config=None, original_method=None):
        """原互动/总结worker共用；网络在锁外，用量提交线程安全。"""
        generation = self.generation
        client = SmartModelClient(self.original, copy.deepcopy(self.cfg),
                                  copy.deepcopy(bridge_config if bridge_config is not None else self.original.bridge.config))
        if original_method is None:
            client.validate_configuration(kind)
        if self.closed or generation != self.generation:
            raise ValueError("配置已变更，本次请求已取消")
        reservation = self.policy.reserve(info, time.time(), kind=kind, check_budget=True)
        result, success = {}, False
        try:
            if original_method is None:
                result = client.generate(info, image, kind, user_text=user_text)
            else:
                text = original_method(info.get('scene', 'general'), info.get('title', ''), info.get('process', ''), image,
                                       observation_context=client._context(info))
                result = {'text': text, 'usage_known': False}
                if not getattr(self.original.engine._model_result, 'success', False):
                    raise SmartModelError(text, result)
            success = (isinstance(result.get('text'), str) and bool(result['text'].strip())) or result.get('no_comment') is True
            if not success:
                raise SmartModelError('模型没有输出可用文字，本次不扣锐评额度', result)
        except SmartModelError as exc:
            result = exc.result
            raise
        finally:
            self.policy.complete(result, success, time.time(), reservation=reservation)
            self.usage_changed.emit()
        if self.closed or generation != self.generation:
            raise ValueError("配置已变更，已丢弃旧模型回复")
        return result

    def generate_engine(self, arguments, kind, *, original_method=None):
        if getattr(getattr(self.original, 'live_voice', None), 'busy', False):
            raise ValueError('实时通话中，请结束后再请求锐评或原聊天')
        info = {"scene": arguments.get("scene", "general"), "title": arguments.get("window_title", ""),
                "process": arguments.get("process_name", "")}
        info = self._describe_request(info, time.time())
        comment = arguments.get("user_comment", "")
        generation = self.generation
        epoch = self.original.bridge.request_epoch
        try:
            allowed, reason = self.policy.budget(time.time(), kind)
            if not allowed:
                raise ValueError(reason)
            allowed, reason = self.policy.request_gate(time.time(), kind)
            if not allowed:
                raise ValueError(reason)
            image = arguments.get("image_b64")
            if not image:
                capture = capture_screen_jpeg(max_width=1280, quality=80)
                if not capture or not capture[1]:
                    raise ValueError("未能截取当前画面，本次没有调用模型")
                image = capture[1]
            try:
                result = self.generate_metered(info, image, kind, user_text=comment, original_method=original_method)
            finally:
                if kind == "user":
                    self.original.engine.context_memory.record_user_comment(info["scene"], info["title"], comment)
            if result.get('no_comment'):
                return ''
            if original_method is None:
                self.original.engine.context_memory.record_critique(
                    info["scene"], info["title"], result["text"], self.original.config_mgr.get("pet_name", "哈Gemi"))
            if kind == 'passive' and original_method is None:
                self.original.bridge.observation_ready.emit({**info, 'text': result['text'], 'observed_at': time.time()})
            return result["text"]
        except Exception as exc:
            self.engine_failed.emit(generation, epoch, str(exc) if isinstance(exc, ValueError) else "模型请求失败，请检查网络和配置")
            raise

    def _engine_failed(self, generation, epoch, message):
        if not self.closed and generation == self.generation and epoch == self.original.bridge.request_epoch:
            self.original._is_analyzing = False
            self._thinking(False)
            self.original.pet.show_critique(message)
            self.original.logger.error('锐评/互动模型失败：' + message)
            self._status(message)

    def request_manual(self):
        if getattr(getattr(self.original, 'live_voice', None), 'busy', False):
            return False
        self._manual_interaction_at = time.time()
        self.policy.note_user_activity(self._manual_interaction_at)
        self.policy.discard_interactions()
        self._pending_candidate = None
        info = self._perceive(self._manual_interaction_at)
        if info.get("is_self"):
            info.update(scene="general", rect=None)
        return self.request(info, "manual")

    def request(self, info, kind="passive"):
        care = kind == 'care'
        if getattr(getattr(self.original, 'live_voice', None), 'busy', False):
            return False
        allowed, reason = self.policy.request_gate(time.time(), kind)
        if not allowed:
            self._status(reason)
            if kind == 'manual':
                self.original.pet.show_critique(reason)
            return False
        desktop = getattr(self.original, 'desktop_control', None)
        if desktop is not None and desktop.busy:
            return False
        if self.closed or self.original._is_analyzing or (self.worker and self.worker.is_alive()):
            return False
        info = dict(info) if care else self._describe_request(info, time.time())
        metered = True
        if kind != 'manual' or self.cfg['enabled']:
            try:
                SmartModelClient(self.original, self.cfg, self.original.bridge.config).validate_configuration(kind)
            except ValueError as exc:
                self.policy.consumed, self.policy.failed_at = True, time.time()
                if not care:
                    self.original.pet.show_critique(str(exc))
                self.original.logger.error('锐评配置检查失败：' + str(exc))
                self._status(str(exc))
                return False
        # 同步捕获此刻画面，后台只进行网络调用，不能延后截图。
        try:
            capture = (None, None) if care else capture_screen_jpeg(max_width=1280, quality=80, crop_rect=info.get("rect"))
            if not care and (not capture or not capture[1]):
                raise ValueError("未能截取当前画面，本次没有调用模型")
        except Exception as exc:  # noqa: BLE001 -- 截图失败不得无图继续付费请求。
            self.original.pet.show_critique(str(exc))
            return False
        if metered:
            try:
                reservation = self.policy.reserve(info, time.time(), kind=kind, check_budget=True)
            except ValueError as exc:
                if not care:
                    self.original.pet.show_critique(str(exc))
                self._status(str(exc))
                return False
        self.last_interaction = time.time()
        self.generation += 1
        generation = self.generation
        self._request_cfg = copy.deepcopy(self.cfg)
        self._bridge_cfg = copy.deepcopy(self.original.bridge.config)
        self.original.bridge.request_epoch += 1
        if not care:
            self.original._is_analyzing, self._owns_busy = True, True
            self._thinking(True)
        image, snapshot = capture[1], copy.deepcopy(info)
        snapshot["_metered"] = metered
        snapshot['_reservation'] = reservation
        snapshot['_request_epoch'] = self.original.bridge.request_epoch
        self._status('养成事件概率命中，正在生成短句' if care else
                     "正在分析当前截图（手动）" if kind == "manual" else "本地门控通过，正在分析截图")

        def work():
            try:
                result = self.generate(snapshot, image, kind)
                success = (isinstance(result.get('text'), str) and bool(result['text'].strip())) or result.get('no_comment') is True
                if not success:
                    result['error'] = '模型没有输出可用文字，本次不扣锐评额度'
            except SmartModelError as exc:
                result, success = dict(exc.result, error=str(exc)), False
            except Exception as exc:  # noqa: BLE001 -- 线程边界必须释放思考状态，不自动重试。
                result, success = {"error": str(exc) if isinstance(exc, ValueError) else "模型请求失败，请检查网络和配置"}, False
            try:
                self.completed.emit((generation, snapshot, kind, result, success))
            except RuntimeError:
                pass

        self.worker = threading.Thread(target=work, daemon=True, name="智能视觉请求")
        self.worker.start()
        return True

    def _complete(self, payload):
        generation, info, kind, result, success = payload
        if info.get("_metered", kind != "manual"):
            self.policy.complete(result, success, time.time(), reservation=info.get('_reservation'))
            self.activity.mark_request(time.time(), self.cfg['event_settings'])
        if self.closed or generation != self.generation:
            self._refresh_thinking()
            return
        if kind == 'care':
            if not success or result.get('no_comment'):
                self._status('养成短句暂不可用，保留本地台词；用量已记账')
                return
            if (not self.cfg['enabled'] or not self.original.auto_mode or self.blocked()
                    or not self.original.pet.isVisible() or time.time() > info['_care_deadline']
                    or self.original.bridge.request_epoch != info['_request_epoch']
                    or self._bubble_text() != info['_care_expected']):
                self._status('养成短句已过期，保留当前对话；用量已记账')
                return
            self.original.tag_reply(result['text'], 'passive')
            self.original.critique_ready.emit(result['text'])
            self._status('养成短句完成，沿用智能陪伴的语音规则')
            return
        self.original._is_analyzing, self._owns_busy = False, False
        self._thinking(False)
        if not success:
            # 失败必须可见，不与换窗口/免打扰导致的过期成功回复一起丢弃。
            self.original.pet.show_critique(result['error'])
            self.original.logger.error('锐评模型失败：' + result['error'])
            self._status(result['error'])
            return
        if kind != "manual" and self.blocked():
            self._status("免打扰或麦克风使用中，已丢弃在途自主回复（用量仍记账）")
            return
        if kind in ('passive', 'icebreaker') and scene_key(get_foreground_window_info(), self.cfg["normalize_title"]) != scene_key(info, self.cfg["normalize_title"]):
            self._status("前台场景已改变，已丢弃过期回复（用量仍记账）")
            return
        if success:
            if result.get('no_comment'):
                self._status('模型确认暂无值得评论的新内容；本次成功已记账')
                return
            if info.get('_metered', kind != 'manual') and not result.get('_original_recorded'):
                self.original.bridge.record_observation({**info, 'text': result['text'], 'observed_at': time.time()})
            self.original.tag_reply(result["text"], 'passive' if kind in ('interaction', 'idle') else kind)
            self.original.critique_ready.emit(result["text"])
            if info.get("_metered", kind != "manual") and not result.get('_original_recorded'):
                self.original.engine.context_memory.record_critique(
                    info.get("scene", "general"), info.get("title", ""), result["text"],
                    self.original.config_mgr.get("pet_name", "哈Gemi"))
            self._status("本次已完成，等待新变化")

    def shutdown(self):
        self.closed = True
        self._thinking(False)
        self.generation += 1
        self.timer.stop()
        self.interaction_timer.stop()
        self.watcher.stop()
