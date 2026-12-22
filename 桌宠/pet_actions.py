"""本地动作目录与按需精灵图缓存，不触发网络或音频。"""

import json
import logging
import queue
import threading
from collections import OrderedDict
from pathlib import Path

from PyQt6.QtGui import QImage, QPixmap

LEGACY_ACTIONS = {
    "idle": {"file": "待机呼吸休闲", "loop": True, "title": "待机呼吸"},
    "thinking": {"file": "工作状态-思考冒泡", "loop": True, "title": "思考冒泡"},
    "happy": {"file": "点击回应-开心跃动", "loop": False, "title": "开心跃动"},
    "dangling": {"file": "被鼠标拖拽悬空反馈", "loop": True, "title": "悬空挣扎"},
    "coding": {"file": "写代码", "loop": True, "title": "写代码"},
    "shocked": {"file": "被吓一跳", "loop": False, "title": "被吓一跳"},
}


def _entry(path, meta, *, identity, title, category, loop=False):
    fields = {key: meta[source] for key, source in (
        ("frame_w", "FrameWidth"), ("frame_h", "FrameHeight"), ("columns", "Columns"),
        ("rows", "Rows"), ("count", "FrameCount"))}
    if any(type(value) is not int or value <= 0 for value in fields.values()):
        raise ValueError("动作帧参数无效")
    if fields["count"] > fields["columns"] * fields["rows"] or not path.is_file():
        raise ValueError("动作帧数据不完整")
    return dict(fields, id=identity, title=title, category=category, path=str(path),
                meta=meta, base_fps=max(1, int(meta.get("SampleFps", 12))), loop=loop)


def load_action_catalog(assets_dir):
    root = Path(assets_dir).resolve()
    catalog = {}
    for key, info in LEGACY_ACTIONS.items():
        directory = root / "dynamic_actions"
        metadata = directory / (info["file"] + ".json")
        image = directory / (info["file"] + ".webp")
        if metadata.is_file() and image.is_file():
            meta = json.loads(metadata.read_text(encoding="utf-8"))
            catalog[key] = _entry(image, meta, identity=info["file"], title=info["title"],
                                  category="原有动作", loop=info["loop"])
    pack = root / "gemini_actions"
    index = pack / "actions.json"
    if not index.is_file():
        return catalog
    try:
        rows = json.loads(index.read_text(encoding="utf-8"))["animations"]
        for row in rows:
            identity = row["id"]
            old_key = next((key for key, info in LEGACY_ACTIONS.items() if info["file"] == identity), None)
            if old_key in catalog:
                catalog[old_key]["category"] = row.get("category", "其他")
                continue
            path = (pack / row["sources"]["webp"]).resolve()
            if not path.is_relative_to(pack) or path.suffix != ".webp":
                raise ValueError("动作资源路径无效")
            meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
            key = old_key or "gemini:" + identity
            catalog[key] = _entry(path, meta, identity=identity, title=row.get("name", identity),
                                  category=row.get("category", "其他"),
                                  loop=LEGACY_ACTIONS[old_key]["loop"] if old_key else False)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logging.getLogger(__name__).warning("Gemini动作包读取未完成，保留可用动作：%s", type(exc).__name__)
    return catalog


class ActionSheetCache:
    """最多保留两张已解码大图，目录本身不持有像素。"""

    def __init__(self, max_entries=2):
        self.max_entries = max(1, int(max_entries))
        self._sheets = OrderedDict()

    def __len__(self):
        return len(self._sheets)

    def get(self, path):
        path = str(path)
        if path in self._sheets:
            self._sheets.move_to_end(path)
            return self._sheets[path]
        pixmap = QPixmap(path)
        if pixmap.isNull():
            raise ValueError("无法读取动画图像")
        self._sheets[path] = pixmap
        while len(self._sheets) > self.max_entries:
            self._sheets.popitem(last=False)
        return pixmap


def action_frames_dir(action):
    """若存在切分后的 1:1 单帧目录则返回路径，否则返回 None。"""
    raw_path = action.get("path") if isinstance(action, dict) else None
    if not raw_path:
        return None
    path = Path(raw_path)
    if path.parent.name == "spritesheet":
        frames_dir = path.parent.parent / "frames" / path.stem
    else:
        frames_dir = path.parent / "frames" / path.stem
    if frames_dir.is_dir() and (frames_dir / "000.webp").is_file():
        return frames_dir
    return None


class LowMemFrameReader:
    """1:1 单帧环形缓冲 + 后台预读器，仅在内存中保留少量帧。"""

    def __init__(self, max_frames=6, prefetch_ahead=2):
        self.max_frames = max(2, int(max_frames))
        self.prefetch_ahead = max(0, int(prefetch_ahead))
        self._pixmaps = OrderedDict()
        self._lock = threading.Lock()
        self._prefetched = OrderedDict()
        self._queued = set()
        self._queue = queue.Queue(maxsize=16)
        self._worker = threading.Thread(target=self._prefetch_loop, name="hakimi-frame-prefetch", daemon=True)
        self._worker.start()

    def __len__(self):
        return len(self._pixmaps)

    def clear(self):
        self._pixmaps.clear()
        with self._lock:
            self._prefetched.clear()
            self._queued.clear()

    def _prefetch_loop(self):
        while True:
            item = self._queue.get()
            if item is None:
                break
            frames_dir, idx = item
            key = (frames_dir, idx)
            try:
                file_path = Path(frames_dir) / f"{idx:03d}.webp"
                if file_path.is_file():
                    img = QImage(str(file_path))
                    if not img.isNull():
                        with self._lock:
                            self._prefetched[key] = img
                            self._prefetched.move_to_end(key)
                            while len(self._prefetched) > max(4, self.prefetch_ahead * 2):
                                self._prefetched.popitem(last=False)
            except Exception:
                pass
            finally:
                with self._lock:
                    self._queued.discard(key)

    def _schedule_prefetch(self, frames_dir_str, current_idx, count, loop_start=0, loop_end=None):
        if self.prefetch_ahead <= 0 or count <= 1:
            return
        start = max(0, int(loop_start))
        end = min(int(count), int(loop_end)) if loop_end is not None else int(count)
        if end <= start:
            start, end = 0, int(count)
        span = end - start
        for offset in range(1, self.prefetch_ahead + 1):
            next_idx = start + ((current_idx - start + offset) % span)
            key = (frames_dir_str, next_idx)
            if key in self._pixmaps:
                continue
            with self._lock:
                if key in self._prefetched or key in self._queued:
                    continue
                self._queued.add(key)
            try:
                self._queue.put_nowait(key)
            except queue.Full:
                with self._lock:
                    self._queued.discard(key)
                break

    def get_frame(self, frames_dir, frame_idx, count, *, loop_start=0, loop_end=None):
        frames_dir_str = str(frames_dir)
        idx = int(frame_idx) % max(1, int(count))
        key = (frames_dir_str, idx)
        if key in self._pixmaps:
            self._pixmaps.move_to_end(key)
            self._schedule_prefetch(frames_dir_str, idx, count, loop_start, loop_end)
            return self._pixmaps[key]

        img = None
        with self._lock:
            img = self._prefetched.pop(key, None)

        if img is not None and not img.isNull():
            pixmap = QPixmap.fromImage(img)
        else:
            pixmap = QPixmap(str(Path(frames_dir_str) / f"{idx:03d}.webp"))
        if pixmap.isNull():
            raise ValueError("无法读取单帧动画图像")

        self._pixmaps[key] = pixmap
        while len(self._pixmaps) > self.max_frames:
            self._pixmaps.popitem(last=False)
        self._schedule_prefetch(frames_dir_str, idx, count, loop_start, loop_end)
        return pixmap
