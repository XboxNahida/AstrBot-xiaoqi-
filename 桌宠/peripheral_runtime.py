"""外设后台监听和提醒调度；设备与模型均不阻塞Qt主线程。"""
import copy
import logging
import re
import threading
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from brain.prompts import get_system_prompt
from peripheral_config import (
    DEVICE_ID,
    DEVICES,
    HEADSET_ID,
    KEYBOARD_ID,
    AlertPolicy,
    render_text,
    sample_max_age,
)
from peripheral_hid import FrameFilter, WindowsBatteryReader

LOG = logging.getLogger(__name__)


def default_reader():
    return WindowsBatteryReader()


def default_query_reader(device):
    from peripheral_devices import WindowsHeadsetReader, WindowsKeyboardReader
    return WindowsKeyboardReader() if device == KEYBOARD_ID else WindowsHeadsetReader()


class PeripheralMonitor(QObject):
    updated = pyqtSignal(dict)

    def __init__(self, parent=None, *, reader_factory=None, device=DEVICE_ID):
        super().__init__(parent)
        self.reader_factory = reader_factory or default_reader
        self.device = device
        self.enabled = self.closed = False
        self.epoch = 0
        self.wake, self.stop = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name='外设只读电量')
        self.thread.start()

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if self.closed or self.enabled == enabled:
            return
        self.epoch += 1
        self.enabled = enabled
        self.wake.set()

    def refresh(self):
        self.wake.set()

    def _emit(self, row, epoch):
        if not self.closed and self.enabled and self.epoch == epoch:
            self.updated.emit(dict(row, device=self.device, monitor_epoch=epoch))

    def _run(self):
        while not self.stop.is_set():
            if not self.enabled:
                self.wake.wait(30)
                self.wake.clear()
                continue
            reader, epoch = None, self.epoch
            try:
                reader = self.reader_factory()
                parser, last_frame = FrameFilter(), time.monotonic()
                last_sample = {'available': False, 'battery': None, 'charging': False, 'full': False,
                               'updated': 0., 'status': '等待接收器电量数据…'}
                signature = None
                self._emit(last_sample, epoch)
                while self.enabled and self.epoch == epoch and not self.stop.is_set():
                    data = reader.read()
                    now = time.monotonic()
                    sample = parser.feed(data, now) if data else None
                    if sample is not None:
                        last_frame = now
                        last_sample = dict(sample, available=True, updated=time.time(), status='已连接')
                    elif now - last_frame > 20:
                        last_sample = dict(last_sample, available=False, status='暂无新数据（可能休眠或离线）')
                    current = (last_sample['available'], last_sample['battery'], last_sample['charging'],
                               last_sample['full'], int(last_sample['updated'] // 5))
                    if current != signature:
                        signature = current
                        self._emit(last_sample, epoch)
                if self.enabled and not self.stop.is_set():
                    continue
            except Exception as exc:  # noqa: BLE001 -- 驱动故障必须隔离，不影响桌宠与其他外设。
                LOG.debug('外设读取暂不可用：%s', type(exc).__name__)
                self._emit({'available': False, 'battery': None, 'charging': False, 'full': False,
                            'updated': 0., 'status': '接收器未连接或被占用，30秒后自动重试'}, epoch)
            finally:
                if reader is not None:
                    try:
                        reader.close()
                    except OSError:
                        LOG.debug('外设句柄关闭失败', exc_info=True)
            self.wake.wait(30)
            self.wake.clear()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.stop.set()
        self.wake.set()
        self.thread.join(timeout=2)


class QueryPeripheralMonitor(PeripheralMonitor):
    """键盘/耳机独立后台轮询，单设备离线不影响鼠标广播或其他外设。"""
    def _run(self):
        while not self.stop.is_set():
            if not self.enabled:
                self.wake.wait(30)
                self.wake.clear()
                continue
            epoch, reader = self.epoch, None
            self.wake.clear()  # 首次启用的唤醒已消费，不紧接着重复查询设备。
            try:
                reader = self.reader_factory()
                while self.enabled and self.epoch == epoch and not self.stop.is_set():
                    sample = reader.read()
                    row = dict(sample, available=True, updated=time.time(), status='已连接') if sample else {
                        'available': False, 'battery': None, 'charging': None, 'full': False,
                        'updated': 0., 'status': '设备离线或电量属性暂不可读，稍后自动重试'}
                    self._emit(row, epoch)
                    self.wake.wait(25)
                    self.wake.clear()
            except Exception as exc:  # noqa: BLE001 -- 隔离单个设备/驱动故障。
                LOG.debug('外设%s暂不可用：%s', self.device, type(exc).__name__)
                self._emit({'available': False, 'battery': None, 'charging': None, 'full': False,
                            'updated': 0., 'status': '设备未连接或电量接口不可用，30秒后重试'}, epoch)
            finally:
                if reader is not None:
                    try:
                        reader.close()
                    except OSError:
                        LOG.debug('外设查询释放失败', exc_info=True)
            if self.stop.is_set():
                break
            if self.enabled and self.epoch != epoch:
                continue
            self.wake.wait(30)
            self.wake.clear()


class PeripheralRuntime(QObject):
    finished = pyqtSignal(int, str, str)

    def __init__(self, controller, panel, root):
        super().__init__(controller)
        self.controller, self.panel = controller, panel
        self.cfg = copy.deepcopy(panel.config)
        self.policy = AlertPolicy(root / 'peripheral_alert_state.json')
        self.closed, self.busy, self.generation = False, False, 0
        self.worker = None
        self.snapshots, self.last_good = {}, {}
        self.charge_pending, self.charge_serial = {}, {}
        self._model_result = None
        self.monitor = PeripheralMonitor(self)
        self.monitors = {DEVICE_ID: self.monitor}
        for device in (KEYBOARD_ID, HEADSET_ID):
            self.monitors[device] = QueryPeripheralMonitor(self, device=device,
                reader_factory=lambda key=device: default_query_reader(key))
        for monitor in self.monitors.values():
            monitor.updated.connect(self._sample)
        panel.settings_saved.connect(self.apply)
        panel.refresh_requested.connect(self.refresh)
        self.finished.connect(self._finished)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        for signal in (controller.settings_win.settings_applied, controller.settings_win.extension.settings_saved):
            signal.connect(self.invalidate)
        self.apply(self.cfg)

    def invalidate(self, *_args):
        self.generation += 1
        self._model_result = None

    def refresh(self):
        for monitor in self.monitors.values():
            monitor.refresh()

    def apply(self, cfg):
        self.invalidate()
        self.charge_pending.clear()
        self.snapshots.clear()  # 保存/重启监测后先建立基线，不推断插拔。
        self.cfg = copy.deepcopy(cfg)
        enabled = cfg['enabled'] and any(cfg['devices'].values()) and not self.closed
        for device, monitor in self.monitors.items():
            monitor.set_enabled(enabled and cfg['devices'].get(device, False))
        if not enabled:
            self.snapshots.clear()
            self.panel.update_status({'status': '外设监测已关闭', 'available': False})
        elif self.policy.error:
            self.panel.feedback.setText(self.policy.error)

    def _sample(self, sample):
        if self.closed or not self.cfg['enabled'] or not self.cfg['devices'].get(sample.get('device')):
            return
        monitor = self.monitors.get(sample.get('device'))
        if monitor is None or sample.get('monitor_epoch', monitor.epoch) != monitor.epoch:
            return
        device = sample['device']
        previous = self.snapshots.get(device, {})
        now = time.time()
        max_age = sample_max_age(device)
        fresh = sample.get('available') and 0 <= now - sample.get('updated', 0) <= max_age
        continuous = (fresh and previous.get('available')
                      and 0 <= now - previous.get('updated', 0) <= max_age)
        if not continuous:
            self.charge_pending.pop(device, None)
            self.charge_serial[device] = self.charge_serial.get(device, 0) + 1
        elif (sample.get('charging') is not None and previous.get('charging') is not None
              and bool(sample.get('charging')) != bool(previous.get('charging'))):
            self.charge_serial[device] = self.charge_serial.get(device, 0) + 1
            event = 'started' if sample.get('charging') else 'stopped'
            self.charge_pending[device] = (event, self.charge_serial[device], now)
        # 不可信充电值/离线只展示最近可信值，不将缓存送去触发规则。
        if sample.get('available') and type(sample.get('battery')) is int:
            self.last_good[device] = sample['battery']
        self.snapshots[device] = dict(sample)
        self.panel.update_status(dict(sample, last_good=self.last_good.get(device)))

    def blocked(self):
        ctrl, pet = self.controller, self.controller.pet
        return bool(getattr(ctrl, '_is_analyzing', False)
                    or getattr(ctrl.bridge, 'busy', False) or getattr(ctrl.bridge, 'summary_busy', False)
                    or any(getattr(getattr(ctrl, name, None), 'busy', False) for name in
                           ('live_voice', 'voice_input', 'screenshot_qa', 'desktop_control'))
                    or getattr(ctrl, '_voice_recording', False)
                    or any(getattr(pet, key, False) for key in ('is_dragging', 'feature_sleeping', '_menu_open'))
                    or not pet.isVisible()
                    or ctrl.smart.blocked()
                    or time.monotonic() < getattr(ctrl.features, 'user_text_until', 0)
                    or pet.interaction_dialog.isVisible())

    def tick(self):
        if self.closed or self.busy or not self.cfg['enabled']:
            return
        if self._model_result is not None:
            generation, text, device, threshold = self._model_result
            sample = self.snapshots.get(device, {})
            if isinstance(threshold, tuple):
                event, serial = threshold
                valid = (serial == self.charge_serial.get(device)
                         and bool(sample.get('charging')) == (event == 'started'))
            else:
                valid = (not sample.get('charging') and type(sample.get('battery')) is int
                         and sample['battery'] <= threshold)
            if (generation != self.generation or not sample.get('available') or not valid
                    or time.time() - sample.get('updated', 0) > sample_max_age(device)):
                self._model_result = None
                return
            if not self.blocked():
                self._model_result = None
                if isinstance(threshold, tuple) and threshold[0] == 'stopped':
                    text = self._remaining_text(text, sample)
                self.controller.pet.show_critique(text)
            return
        for device, (event, serial, stamp) in list(self.charge_pending.items()):
            sample = self.snapshots.get(device, {})
            rule = self.cfg.get('charge_events', {}).get(device, {}).get(event, {})
            if (not rule.get('enabled') or not sample.get('available') or time.time() - stamp > 20
                    or time.time() - sample.get('updated', 0) > sample_max_age(device)):
                self.charge_pending.pop(device, None)
                continue
            if self.blocked():
                return
            # 拔线后的首帧可能尚无可信百分比，等待随后读数，不能拿充电缓存冒充当前电量。
            if event == 'stopped' and type(sample.get('battery')) is not int:
                continue
            self.charge_pending.pop(device, None)
            rule = dict(rule, device=device, event=event, threshold=(event, serial))
            fallback = render_text(dict(rule, threshold='不适用'), sample.get('battery'), self.cfg.get('names'))
            if event == 'stopped':
                fallback = self._remaining_text(fallback, sample)
            if rule['mode'] == 'local':
                self.controller.pet.show_critique(fallback)
            else:
                self._request_model(rule, sample, fallback)
            return
        for device, sample in self.snapshots.items():
            if time.time() - sample.get('updated', 0) > sample_max_age(device):
                continue
            try:
                rule = self.policy.candidate(device, sample, self.cfg)
                if rule is None or self.blocked():
                    continue
                fallback = render_text(rule, sample['battery'], self.cfg.get('names'))
                self.policy.consume(device, rule, self.cfg)
            except (OSError, ValueError) as exc:
                self.panel.feedback.setText('外设提醒未发送：无法保存提醒状态。' + type(exc).__name__)
                return
            if rule['mode'] == 'local':
                self.controller.pet.show_critique(fallback)
            else:
                self._request_model(rule, sample, fallback)
            break

    @staticmethod
    def _remaining_text(text, sample):
        battery = sample.get('battery')
        if type(battery) is int:
            # 模型生成期间电量可能变化，旧百分比直接替换，不能并列两个相互矛盾的值。
            text = re.sub(r'\d+(?:\.\d+)?\s*[%％]', f'{battery}%', text)
        if type(battery) is int and f'{battery}%' not in text:
            return f'{text.rstrip()} 剩余电量：{battery}%。'
        return text

    def _request_model(self, rule, sample, fallback):
        self.busy = True
        self._request_target = (rule['device'], rule['threshold'])
        generation = self.generation
        config = copy.deepcopy(self.controller.bridge.config)
        mgr = self.controller.config_mgr
        system = get_system_prompt(mgr.get('pet_name'), mgr.get('catchphrases'),
                                   mgr.get('custom_system_prompt', ''), persona_style=mgr.get('persona_style'))
        name = self.cfg.get('names', {}).get(rule['device'], DEVICES[rule['device']]).strip()
        charge_state = '充电状态不可读取' if sample.get('charging_supported') is False else '未充电'
        prompt = (f"外设低电量提醒：{name}，当前{sample['battery']}%，"
                  f"提醒阈值{rule['threshold']}%，{charge_state}。请按人设用1～2句中文提醒充电，"
                  '只输出提醒，不编造桌面活动，不调用工具。')
        if rule.get('event'):
            action = '开始充电' if rule['event'] == 'started' else '取消充电'
            prompt = (f"外设状态提醒：{name}刚刚{action}。"
                      '请按人设用一句中文告知，不编造电量、桌面活动，不调用工具。')
            if rule['event'] == 'stopped':
                prompt = (f"外设剩余电量播报：{name}刚刚停止充电，当前可信剩余电量为{sample['battery']}%。"
                          '请按人设用一句中文明确报告这个剩余百分比，不催促充电，'
                          '不编造电量或桌面活动，不调用工具。')
        self.panel.feedback.setText('正在生成电量提醒…（仅文字，不截图）')

        def work():
            text, error = '', ''
            try:
                text = self.controller.bridge._transport(prompt, config, system)
                if not isinstance(text, str) or not text.strip():
                    raise ValueError('模型未返回文字')
                text = re.sub(r'^\s*\[[a-zA-Z_ -]+\]\s*', '', text).strip()[:1000]
                if not text:
                    raise ValueError('模型未返回文字')
            except Exception as exc:  # noqa: BLE001 -- 一次失败即本地兜底，禁止无限重试。
                text, error = fallback, type(exc).__name__
            if not self.closed:
                self.finished.emit(generation, text, error)
        self.worker = threading.Thread(target=work, daemon=True, name='外设电量提醒')
        self.worker.start()

    def _finished(self, generation, text, error):
        self.busy = False
        if self.closed or generation != self.generation:
            return
        self.panel.feedback.setText('模型提醒失败，已使用本地文案。' if error else '电量提醒已生成。')
        self._model_result = (generation, text, *self._request_target)
        self.tick()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.invalidate()
        self.timer.stop()
        for monitor in self.monitors.values():
            monitor.close()
        self.busy = False
