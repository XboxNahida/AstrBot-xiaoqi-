"""低内存 1:1 单帧流式读取与默认开启开关的回归测试。"""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])


def test_low_memory_mode_default_on_and_in_release_defaults():
    from config_manager import DEFAULT_CONFIG
    from release_build import release_defaults

    assert DEFAULT_CONFIG["low_memory_mode"] is True
    assert release_defaults()["low_memory_mode"] is True


def test_low_mem_frame_reader_ring_buffer_eviction(tmp_path):
    from pet_actions import LowMemFrameReader

    frames_dir = tmp_path / "frames"
    frames_dir.mkdir()
    for i in range(6):
        px = QPixmap(32, 24)
        px.fill(QColor(i * 30, 60, 120))
        assert px.save(str(frames_dir / f"{i:03d}.webp"), "WEBP")

    reader = LowMemFrameReader(max_frames=3, prefetch_ahead=1)
    for i in range(6):
        pm = reader.get_frame(frames_dir, i, 6)
        assert not pm.isNull()
        assert pm.width() == 32 and pm.height() == 24
        assert len(reader) <= 3
    reader.clear()
    assert len(reader) == 0


def test_dynamic_pet_uses_low_memory_streaming_by_default(monkeypatch, tmp_path):
    from config_manager import ConfigManager
    from ui.dynamic_pet_widget import DynamicDesktopPetWidget

    cfg = ConfigManager.__new__(ConfigManager)
    cfg.config = {"low_memory_mode": True, "target_height": 250, "dynamic_fps": 15}
    cfg.get = lambda k, d=None: cfg.config.get(k, d)

    pet = DynamicDesktopPetWidget(config_mgr=cfg)
    try:
        assert pet.low_memory_mode is True
        assert len(pet._sheet_cache) == 0
        pixmap, src = pet.current_frame_pixmap_and_source(0)
        assert not pixmap.isNull()
        assert pixmap.width() == 640 and pixmap.height() == 360
        assert src.width() == 640 and src.height() == 360
        assert len(pet._sheet_cache) == 0

        pet.set_low_memory_mode(False)
        assert pet.low_memory_mode is False
        pixmap2, src2 = pet.current_frame_pixmap_and_source(0)
        assert not pixmap2.isNull()
        assert len(pet._sheet_cache) >= 1

        pet.set_low_memory_mode(True)
        assert len(pet._sheet_cache) == 0
    finally:
        pet.physics_timer.stop()
        pet.close()


def test_hakimi_fx_streams_1to1_frames_without_sheet_cache():
    from PyQt6.QtWidgets import QWidget
    from app_paths import ASSETS_DIR
    from hakimi_fx import HakimiFxOverlay

    pet = QWidget()
    pet.resize(300, 300)
    pet.low_memory_mode = True
    fx = HakimiFxOverlay(pet, assets_dir=Path(ASSETS_DIR) / "hakimi_fx")
    try:
        assert fx.play("click_happy") is True
        assert fx._streaming_frames is True
        assert len(fx._sheet_cache) == 0
        target, sheet, source, _ = fx.frame_mapping()
        assert sheet.width() == 600 and sheet.height() == 400
        assert source.width() == 600 and source.height() == 400
    finally:
        fx.close()
        pet.close()
